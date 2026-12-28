"""Manual sourcing safeguards for historical application rows and receipts."""
import json
import re
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from . import native_sourcing as sheets
from . import sourcing_filters as filters
from .db import atomic_write
from .sourcing_postings import specification

SCHEMA = """
CREATE TABLE IF NOT EXISTS auto_bid_jobs (
 id TEXT PRIMARY KEY, account_id INTEGER NOT NULL, generation TEXT NOT NULL,
 posting_key TEXT NOT NULL, source TEXT NOT NULL, source_job_id TEXT, company TEXT NOT NULL,
 role TEXT NOT NULL, url TEXT NOT NULL, variant TEXT NOT NULL, tab_id INTEGER, native_row TEXT UNIQUE,
 status TEXT NOT NULL, reason TEXT, attempt TEXT, owner TEXT, mode TEXT, lease REAL,
 category TEXT NOT NULL DEFAULT 'one-page',
 UNIQUE(account_id,generation,posting_key)
);
CREATE UNIQUE INDEX IF NOT EXISTS auto_bid_source_id
 ON auto_bid_jobs(account_id,generation,source,source_job_id) WHERE source_job_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS auto_bid_tab ON auto_bid_jobs(tab_id);
CREATE TABLE IF NOT EXISTS auto_bid_events (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, generation TEXT NOT NULL,
 job_id TEXT, status TEXT, reason TEXT, attempt TEXT, actor TEXT, operation TEXT, digest TEXT,
 response TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(account_id,generation,operation)
);
CREATE INDEX IF NOT EXISTS auto_bid_feed ON auto_bid_events(account_id,generation,seq) WHERE status IS NOT NULL;
"""


def install_triggers(conn):
    # Retain the original row identity even when SQLite cascades away the editor row.
    for verb, condition in (("INSERT", ""), ("UPDATE", " WHEN OLD.status IS NOT NEW.status OR OLD.reason IS NOT NEW.reason")):
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS auto_bid_feed_{verb.lower()} AFTER {verb} ON auto_bid_jobs{condition}
            BEGIN INSERT INTO auto_bid_events(account_id,generation,job_id,status,reason,attempt,actor)
            VALUES(NEW.account_id,NEW.generation,NEW.id,NEW.status,NEW.reason,NEW.attempt,NEW.owner); END""")
    for name, event, where, reason in [
        ("row_deleted","BEFORE DELETE ON native_rows","native_row=OLD.id","row_deleted"),
        ("sheet_archived","AFTER UPDATE OF archived ON native_tabs WHEN NEW.archived=1","tab_id=NEW.id","sheet_archived"),
        ("identity_edited","AFTER UPDATE OF value ON native_cells WHEN NEW.value!=OLD.value AND EXISTS "
         "(SELECT 1 FROM native_columns WHERE id=NEW.column_id AND kind IN ('company','role','link'))",
         "native_row=NEW.row_id","row_edited"),
        *[(f"row_checked_{verb.lower()}",f"AFTER {verb} ON native_cells WHEN NEW.value='true' AND EXISTS "
           "(SELECT 1 FROM native_columns WHERE id=NEW.column_id AND kind='check')","native_row=NEW.row_id","row_checked")
          for verb in ("INSERT","UPDATE")],
    ]:
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS auto_bid_{name} {event}
            BEGIN UPDATE auto_bid_jobs
              SET status=CASE WHEN status IN ('queued','claimed') THEN 'cancelled' ELSE 'needs_verification' END,
                  reason='{reason}', lease=NULL
              WHERE {where} AND status IN ('queued','claimed','exposed','submitting','needs_verification'); END""")


class QueueError(ValueError):
    def __init__(self, code, status_code=409):
        self.code = code
        self.status_code = status_code
        super().__init__(code)


def _uuid(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError, TypeError):
        raise QueueError("invalid_operation_id", 422) from None


def _account(conn, account_id):
    row = conn.execute("SELECT created_at,enabled FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not row:
        raise QueueError("account_not_found", 404)
    return row


def _assigned(conn, account_id):
    day = sheets._chicago_today()
    return [r[0] for r in conn.execute("""SELECT DISTINCT p.id FROM bidder_assignments s
        JOIN bidders p ON p.id=s.bidder_id WHERE s.account_id=? AND s.start_date<=?
        AND (s.end_date IS NULL OR s.end_date>=?) AND p.removed_at IS NULL
        AND (p.disabled_at IS NULL OR p.disabled_at>?)""", (account_id,day,day,day))]


def credential_scope(conn, account_id, bidder_id):
    account = _account(conn, account_id)
    if not account["enabled"] or bidder_id not in _assigned(conn, account_id):
        raise QueueError("assignment_inactive", 403)
    return account["created_at"]


def _expire(conn, account_id, gen):
    conn.execute("""UPDATE auto_bid_jobs SET status='queued',reason='lease_expired',attempt=NULL,owner=NULL,mode=NULL,lease=NULL
        WHERE account_id=? AND generation=? AND status='claimed' AND lease<=?""",(account_id,gen,time.time()))


def _replay(conn, account_id, generation, operation, payload):
    row = conn.execute("""SELECT digest,response FROM auto_bid_events WHERE account_id=? AND generation=?
        AND operation=?""",(account_id,generation,operation)).fetchone()
    if row:
        if row["digest"] != sheets.fingerprint(payload):
            raise QueueError("idempotency_conflict")
        return json.loads(row["response"])
    return None


def _remember(conn, account_id, gen, operation, payload, result, actor):
    conn.execute("""INSERT INTO auto_bid_events(account_id,generation,operation,digest,response,actor,job_id,attempt)
        VALUES(?,?,?,?,?,?,?,?)""",(account_id,gen,operation,sheets.fingerprint(payload),json.dumps(result),
                                    actor,result.get("queueItemId"),result.get("attemptId")))
    return result


def _text(value, length):
    return isinstance(value,str) and 0<len(value.strip())<=length and not any(ord(c)<32 for c in value)


def _destination(url):
    if not _text(url, 2048) or url.strip()!=url or "\\" in url:
        return None
    spec = specification(url)
    if not spec or spec[0] not in ("greenhouse","lever","ashby"):
        return None
    parts = urlsplit(url)
    provider, org, jid = spec
    path = parts.path.rstrip("/")
    if provider=="greenhouse":
        if path in ("/embed/job_app","/embed/job_board"):
            if path!="/embed/job_app" or any(len(parse_qs(parts.query).get(k,[]))!=1 for k in ("for","token")):
                return None
        elif path!=f"/{org}/jobs/{jid}":
            return None
        canonical = f"https://job-boards.greenhouse.io/{org}/jobs/{jid}"
    else:
        # The native metadata extractor accepts extra path components for discovery.
        if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",jid):
            return None
        suffix = "application" if provider == "ashby" else "apply"
        if path.lower() not in (f"/{org}/{jid}".lower(), f"/{org}/{jid}/{suffix}".lower()):
            return None
        canonical = f"https://{parts.hostname.lower()}/{org}/{jid}/{suffix}"
    return spec,canonical


def _rules(conn, account_id):
    return ([(filters.company_key(x),x) for x in filters.companies(conn)],
            [(filters.role_key(x),x) for x in filters.roles(conn,account_id)])


def _rule(rules,company,role):
    for (items, normalized, reason) in ((rules[0],filters.company_key(company),"blocked_company"),
                                        (rules[1],filters.role_key(role),"blocked_role")):
        for key, original in items:
            if key in normalized:
                return {"reason":reason,"matchedRule":original}
    return None


def _history(conn, account_id):
    from .confirmation_counts import receipt_references
    found = set()
    for row in conn.execute("""SELECT company,job_refs FROM application_receipts WHERE account_id=?
        AND category IN ('application_ack','interview_invite','rejection') AND job_refs!='[]'""",(account_id,)):
        company = filters.company_key(row["company"])
        if company:
            found.update((company,ref) for ref in receipt_references(row["job_refs"]))
    return found


def _job(conn,account_id,gen,item):
    row=conn.execute("SELECT * FROM auto_bid_jobs WHERE id=? AND account_id=? AND generation=?",(item,account_id,gen)).fetchone()
    if not row:
        raise QueueError("queue_item_not_found",404)
    return row


def _eligible(conn,job,bidder_id):
    if not _account(conn,job["account_id"])["enabled"]:
        raise QueueError("account_disabled")
    tab=conn.execute("""SELECT t.*,b.bidder_id FROM native_tabs t JOIN native_books b ON b.id=t.book_id
        WHERE t.id=? AND t.account_id=? AND t.archived=0""", (job["tab_id"],job["account_id"])).fetchone()
    if not tab or tab["bidder_id"] not in _assigned(conn,job["account_id"]):
        raise QueueError("assignment_changed")
    rule=_rule(_rules(conn,job["account_id"]),job["company"],job["role"])
    if rule:
        raise QueueError(rule["reason"])
    destination=_destination(job["url"])
    if not destination:
        raise QueueError("unsupported_application")
    row=conn.execute("SELECT created_at FROM native_rows WHERE id=? AND tab_id=?",(job["native_row"],tab["id"])).fetchone()
    if not row or row["created_at"] is None or row["created_at"] <= time.time()-sheets.LIFETIME_SECONDS:
        raise QueueError("row_unavailable")
    cells={r["kind"]:r["value"] for r in conn.execute("""SELECT col.kind,c.value FROM native_cells c
        JOIN native_columns col ON col.id=c.column_id WHERE c.row_id=?""",(job["native_row"],))}
    if cells.get("check")=="true" or any(cells.get(k)!=job[v] for k,v in (("link","url"),("company","company"),("role","role"))):
        raise QueueError("row_changed")
    if (filters.company_key(job["company"]),destination[0][2].casefold()) in _history(conn,job["account_id"]):
        raise QueueError("previously_applied")


def _reply(job):
    data={"queueItemId":job["id"],"attemptId":job["attempt"],"status":job["status"]}
    if job["lease"] is not None:
        data["leaseExpiresAt"]=datetime.fromtimestamp(job["lease"],timezone.utc).isoformat()
    return data


def _transition(conn,job,status,reason,*,attempt,owner,mode,lease=None):
    conn.execute("""UPDATE auto_bid_jobs SET status=?,reason=?,attempt=?,owner=?,mode=?,lease=? WHERE id=?""",
                 (status,reason,attempt,owner,mode,lease,job["id"]))
    return _job(conn,job["account_id"],job["generation"],job["id"])


def _move(conn,job,status,reason=None):
    return _transition(conn,job,status,reason,attempt=job["attempt"],owner=job["owner"],mode=job["mode"])


def _release(conn,job):
    # An invalidated exposed job may be reconciled, but cannot be made runnable again.
    status = "cancelled" if job["reason"] in ("row_checked","row_deleted","row_edited","sheet_archived") else "queued"
    return _transition(conn,job,status,job["reason"] if status=="cancelled" else None,attempt=None,owner=None,mode=None)


def _attempt(job, attempt, owner, *, admin=False):
    if not attempt or job["attempt"]!=attempt or (job["owner"]!=owner and not admin):
        raise QueueError("attempt_conflict")


def _finish(conn,job,result,evidence,*,admin=False,manual=False):
    status=job["status"]
    if status not in ("claimed","exposed","submitting","needs_verification"):
        raise QueueError("attempt_state_conflict")
    if result=="not_submitted":
        if admin and evidence=="operator_reconciliation":
            return _release(conn,job)
        if (status,evidence) not in (("claimed","before_exposure"),("exposed","no_click_tab_closed")):
            raise QueueError("dispatch_unresolved")
        return _release(conn,job)
    if result=="needs_verification" and evidence in ("ambiguous_dispatch","operator_reconciliation") and status!="claimed":
        return _move(conn,job,"needs_verification",job["reason"] or "ambiguous_dispatch")
    if result=="submitted" and evidence in ("browser_confirmation","operator_reconciliation") and status!="claimed":
        return _move(conn,job,"submitted",evidence)
    raise QueueError("invalid_evidence",422)


def confirm_receipt(conn, row_id, message_id):
    from .confirmation_counts import receipt_references
    job = conn.execute("SELECT * FROM auto_bid_jobs WHERE native_row=?", (row_id,)).fetchone()
    if not job or job["status"] == "submitted":
        return
    receipt = conn.execute("""SELECT company,job_refs FROM application_receipts
        WHERE account_id=? AND message_id=?""", (job["account_id"], message_id)).fetchone()
    destination = _destination(job["url"])
    if (receipt and destination and filters.company_key(receipt["company"]) == filters.company_key(job["company"])
            and destination[0][2].casefold() in receipt_references(receipt["job_refs"])):
        _move(conn, job, "submitted", "mailbox_confirmation")


def row_statuses(conn,tab_id):
    return {r["native_row"]:{"queueItemId":r["id"],"status":r["status"],"source":r["source"],"category":r["category"],
            **{k:r[v] for k,v in (("mode","mode"),("reason","reason"),("attemptId","attempt")) if r[v]}}
        for r in conn.execute("""SELECT j.* FROM auto_bid_jobs j JOIN native_rows r ON r.id=j.native_row
            WHERE j.tab_id=? AND r.tab_id=j.tab_id""",(tab_id,))}


def _manual_job(conn,tab,row_id):
    return conn.execute("""SELECT j.* FROM auto_bid_jobs j JOIN accounts a ON a.id=j.account_id AND a.created_at=j.generation
        WHERE j.tab_id=? AND j.native_row=? AND j.account_id=?""",(tab["id"],row_id,tab["account_id"])).fetchone()


def _operator_id(conn,job,operator,*,recovery=False):
    if not isinstance(operator,str):
        raise QueueError("operator_required",403)
    if operator.startswith("admin:"):
        return None
    if not re.fullmatch(r"bidder:\d+",operator):
        raise QueueError("operator_required",403)
    bidder=int(operator.split(":")[1])
    credential_scope(conn,job["account_id"],bidder)
    owner=conn.execute("SELECT b.bidder_id FROM native_tabs t JOIN native_books b ON b.id=t.book_id WHERE t.id=?",(job["tab_id"],)).fetchone()
    if not owner or owner[0]!=bidder:
        raise QueueError("operator_scope",403)
    return bidder


def manual_open(conn,tab,row_id,job_created_at,operation_id,operator):
    with atomic_write(conn):
        job=_manual_job(conn,tab,row_id)
        if job is None or job["category"] == "complex":
            return None
        op=_uuid(operation_id)
        a,gen=job["account_id"],job["generation"]
        bidder=_operator_id(conn,job,operator)
        _expire(conn,a,gen)
        job=_job(conn,a,gen,job["id"])
        _eligible(conn,job,bidder)
        identity=["manual_open",operator,tab["id"],row_id,job_created_at]
        prior=_replay(conn,a,gen,op,identity)
        if prior is not None:
            if job["attempt"]!=prior["attemptId"] or job["status"]!="exposed":
                raise QueueError("attempt_superseded")
            return prior
        if job["status"]!="queued":
            raise QueueError("item_unavailable")
        if not sheets.mark_link_opened(conn,tab,row_id,job_created_at):
            raise QueueError("row_changed")
        job=_transition(conn,job,"exposed",None,attempt=str(uuid.uuid4()),owner=operator,mode="manual")
        return _remember(conn,a,gen,op,identity,_reply(job)|{"applyUrl":job["url"]},operator)


def _resolve(conn,job,payload,operator):
    op=_uuid(payload.get("operationId"))
    _operator_id(conn,job,operator,recovery=True)
    a,gen=job["account_id"],job["generation"]
    identity=["manual_outcome",job["id"],operator,payload]
    prior=_replay(conn,a,gen,op,identity)
    if prior is not None:
        return prior
    admin=operator.startswith("admin:")
    _attempt(job,payload.get("attemptId"),operator,admin=admin)
    outcome=payload.get("outcome")
    evidence=payload.get("evidence") or {"submitted":"browser_confirmation","needs_verification":"ambiguous_dispatch",
                                         "not_submitted":"no_click_tab_closed"}.get(outcome)
    if evidence=="operator_reconciliation" and not admin:
        raise QueueError("operator_scope",403)
    changed=_finish(conn,job,outcome,evidence,admin=admin,manual=True)
    return _remember(conn,a,gen,op,identity,_reply(changed)|{"attemptId":job["attempt"]},operator)


def manual_outcome(conn,tab,row_id,payload,operator):
    with atomic_write(conn):
        job=_manual_job(conn,tab,row_id)
        if not job:
            raise QueueError("queue_item_not_found",404)
        return _resolve(conn,job,payload,operator)
