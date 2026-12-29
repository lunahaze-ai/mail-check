"""Admin-only Pilot profiles. Application receipts stay in the workspace inbox."""
import base64
import json
import re
import time
import uuid
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .. import db, account_profiles, pilot_extract

KEYS = set("authorized unrestricted sponsor languages english salary notice remote hybrid onsite relocation".split())
CONTACT = set("name phone address home linkedin github portfolio website".split())
ACTIVE = """ FROM accounts a LEFT JOIN pilot_profiles p ON a.id=p.account_id
 AND a.created_at=p.generation AND a.email=p.email WHERE a.enabled=1"""


def admin(request: Request, response: Response):
    actor = request.headers.get("x-offerpath-operator", "")
    if not actor.startswith("admin:") or request.headers.get("x-offerpath-viewer"):
        raise HTTPException(403, "Admin required")
    response.headers["Cache-Control"] = "private, no-store"
    return actor


def check(ok):
    if not ok:
        raise HTTPException(422, "Check the profile, answers and PDF.")


def plain(value):
    return isinstance(value, str) and len(value) <= 240 and not re.search(r"[\x00-\x1f|<>\[\]]", value)


def validate_fields(fields):
    check(isinstance(fields, dict) and fields.keys() <= CONTACT | {"same"})
    check(all(plain(fields[k]) for k in CONTACT & fields.keys()))
    name = fields.get("name", "")
    if (name != " ".join(name.split()) or len(name.split()) < 2 or len(name) > 75
            or re.search(r'[:*?"/\\]| · |^[.-]|\.$', name)):
        raise HTTPException(422, "Enter a first and last name without file path characters.")
    if fields.get("phone") and not re.fullmatch(r"[0-9+() .-]{7,28}", fields["phone"]):
        raise HTTPException(422, "Check the applicant phone number.")
    for key in ("linkedin","github","portfolio","website"):
        value = fields.get(key)
        if not value:
            continue
        url = urlsplit(value if "://" in value else "https://"+value)
        domain = (url.hostname or "").removeprefix("www.")
        if (url.scheme not in ("http","https") or "." not in domain or url.username is not None
                or re.search(r"[\s\\]", value)
                or key == "linkedin" and (domain != "linkedin.com" or not url.path.startswith("/in/"))
                or key == "github" and (domain != "github.com" or not re.fullmatch(r"/[\w-]+/?", url.path))):
            raise HTTPException(422, "Check the "+key+" link.")
    check(type(fields.get("same")) is bool)


def answers(data):
    check(isinstance(data, dict) and data.keys() <= KEYS)
    for key, value in data.items():
        check(plain(value) and len(value) <= 180)
        if key == "notice":
            check(value in ("", "1 week", "2 weeks", "3 weeks", "4 weeks"))
        elif key == "salary" and value:
            match = re.fullmatch(r"\$?(\d{4,7})[-–]\$?(\d{4,7})", value.replace(",", "").replace(" ", ""))
            check(match and 0 < int(match[1]) <= int(match[2]))
        elif key not in ("languages", "english"):
            check(value in ("Yes", "No", ""))
    return data


def defaults(c):
    row = c.execute("SELECT revision,answers FROM pilot_defaults WHERE id=1").fetchone()
    return dict(version=row[0], values=json.loads(row[1])) if row else dict(version="", values={})


def sync_defaults(c):
    # Invalidate cached companion snapshots that included applicant overrides.
    shared = defaults(c)
    return {**shared, "version": "shared-only-" + shared["version"]}


def account(c, aid):
    row = c.execute("SELECT a.email,a.created_at,p.revision,p.fields,p.resume" + ACTIVE + " AND a.id=?", (aid,)).fetchone()
    if not row:
        raise HTTPException(404, "Mailbox unavailable")
    return row


def words(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


MAIL_DOMAINS = {"greenhouse": ("greenhouse.io", "greenhouse-mail.io"),
                "lever": ("lever.co",), "ashby": ("ashbyhq.com",)}
BOARD_HOSTS = {"greenhouse": {"boards.greenhouse.io","job-boards.greenhouse.io"},
               "lever": {"jobs.lever.co","jobs.eu.lever.co"}, "ashby": {"jobs.ashbyhq.com"}}


def posting_ids(provider, raw):
    """Only accept job IDs from the provider's own board URLs."""
    ids = set()
    for value in re.findall(r'https://[^\s<>"\']+', raw):
        try:
            url = urlsplit(value.rstrip(".,;)").replace("&amp;", "&"))
        except ValueError:
            return {None}
        if url.netloc not in BOARD_HOSTS[provider]:
            continue
        if provider == "greenhouse":
            match = re.fullmatch(r"/[\w-]+/jobs/(\d+)/?", url.path)
            if url.path.rstrip("/") == "/embed/job_app":
                tokens = parse_qs(url.query).get("token", [])
                ids.add(tokens[0] if len(tokens)==1 and tokens[0].isdigit() else None)
        else:
            match = re.fullmatch(r"/[\w.-]+/([a-f0-9-]{36})(?:/apply|/application)?/?", url.path)
        if match:
            ids.add(match[1])
    return ids


def verification_rows(c, actor):
    # Include closed and other operators' attempts in collision checks. Never
    # reassign their mail to a second application when a tab finishes first.
    now = int(time.time())
    rows = c.execute("""SELECT w.*,a.email,p.revision AS current_revision,x.title,x.provider,x.posting,x.closed
        FROM pilot_waits w JOIN pilot_wait_context x USING(attempt)
        JOIN pilot_profiles p ON w.account_id=p.account_id
        JOIN accounts a ON a.id=p.account_id AND a.email=p.email AND a.created_at=p.generation
        WHERE a.enabled=1 AND w.started>?""", (now-1200,)).fetchall()
    hits = {w["attempt"]: [] for w in rows}
    possible = set()
    for aid in {w["account_id"] for w in rows if w["operator"] == actor and not w["closed"] and w["started"] > now-600}:
        group = [w for w in rows if w["account_id"] == aid]
        mail = c.execute("""SELECT id,from_addr,subject,substr(body_text,1,12000),unixepoch(date_utc)
            FROM messages WHERE account_id=? AND date_utc >= date(?, 'unixepoch') AND unixepoch(date_utc) BETWEEN ? AND ?
            AND unixepoch(fetched_at)>=? ORDER BY date_utc DESC LIMIT 101""",
            (aid, now-660, now-660, now+30, now-660)).fetchall()
        if len(mail) > 100:
            possible.update(w["attempt"] for w in group)
            continue
        for mid, sender, subject, body, sent in mail:
            raw = f"{subject or ''} {body or ''}".casefold()
            text = " " + words(re.sub(r"https?://\S+", " ",raw)) + " "
            if (not re.search(r"\b(?:verification|confirmation|security|one time) code\b", text)
                    or not re.search(r"\b(?:application|applying|applied)\b", text)
                    or re.search(r"\b(?:password|sign in|log in|login|two factor|account access|reset)\b", text)):
                continue
            candidates = []
            for w in group:
                if not w["started"]-60 <= sent <= w["started"]+600:
                    continue
                company = words(w["employer"])
                if not company or f" {company} " not in text:
                    continue
                possible.add(w["attempt"])
                address = (sender or "").strip().casefold()
                if not re.fullmatch(r"[^@\s<>]+@[a-z0-9.-]+", address):
                    continue
                domain = address.split("@")[1]
                allowed = MAIL_DOMAINS.get(w["provider"], ())
                if not any(domain == d or domain.endswith("."+d) for d in allowed):
                    continue
                ids = posting_ids(w["provider"], raw)
                role = words(w["title"])
                if ids:
                    if ids != {w["posting"].casefold()}:
                        continue
                elif (len(role) < 3 or f" {role} " not in text
                      or re.search(r"\b(?:senior|junior|lead|staff|principal|sr|jr) "+re.escape(role)+r"\b", text)
                      or re.search(r"\b"+re.escape(role)+r" (?:i{1,3}|iv|[1-9])\b", text)):
                    continue
                candidates.append(w["attempt"])
            for attempt in candidates:
                hits[attempt].append(mid if len(candidates)==1 else None)
    for w in rows:
        key = w["attempt"]
        if w["revision"] != w["current_revision"] or w["operator"] != actor or w["closed"] or w["started"] <= now-600:
            continue
        mid = hits[key][0] if len(hits[key])==1 else None
        yield dict(attempt=key, email=w["email"], employer=w["employer"], title=w["title"],
                   ready=bool(mid), status="ready" if mid else "review" if key in possible else "waiting",
                   messageId=mid, account=w["account_id"])


def install(app):
    router = APIRouter(prefix="/api/pilot", dependencies=[Depends(admin)])

    @router.get("/directory")
    def directory():
        # Frequent authorization checks need neither contact details nor answer values.
        with db.session() as c:
            rows = c.execute("SELECT a.id,a.email,p.revision,p.fields,a.created_at" + ACTIVE + " AND p.revision IS NOT NULL")
            return dict(defaults={"version": sync_defaults(c)["version"]}, accounts=[
                dict(id=i, email=email, revision=rev, generation=generation, fields={"name": json.loads(data)["fields"]["name"]})
                for i, email, rev, data, generation in rows])

    @router.get("/profiles")
    def profiles():
        with db.session() as c:
            rows = c.execute("SELECT a.id,a.email,p.revision,p.fields" + ACTIVE + " ORDER BY a.id")
            return dict(defaults=defaults(c), accounts=[
                dict(id=i, email=email, revision=rev or "", fields=json.loads(data)["fields"] if data else None)
                for i, email, rev, data in rows])

    @router.get("/profiles/{aid}")
    def download(aid: int):
        with db.session() as c:
            email, _, rev, fields, pdf = account(c, aid)
            if not rev:
                raise HTTPException(404)
            return dict(email=email, revision=rev, pdf=pdf, defaults=sync_defaults(c), fields=json.loads(fields)["fields"], overrides={})

    @router.post("/profiles/{aid}/suggest")
    def suggest(aid: int, body: dict):
        with db.session() as c:
            email, _, rev, _, saved = account(c, aid)
            if body.get("email") != email or body.get("revision") != (rev or ""):
                raise HTTPException(409, "Mailbox changed. Reload settings.")
            text, meta, token = pilot_extract.source(c, aid)
            stored = account_profiles.resume_bytes(c, aid)
        raw = stored["data"] if stored else b""
        if body.get("pdf"):
            check(isinstance(body["pdf"],str) and len(body["pdf"])<=2796204)
            try:
                raw = base64.b64decode(body["pdf"], validate=True)
            except ValueError:
                raise HTTPException(422,"Invalid PDF") from None
            check(raw.startswith(b"%PDF-") and len(raw)<=2097152)
        elif saved and not raw:
            raw = base64.b64decode(saved)
        result = pilot_extract.suggest(text, raw, email)
        reusable = bool(stored and not body.get("pdf") and raw.startswith(b"%PDF-")
                        and b"%%EOF" in raw[-1024:] and len(raw)<=2097152 and not result["mismatch"])
        return dict(**result,source=token,filename=meta.get("filename",""),reusable=reusable)

    @router.post("/defaults")
    def save_defaults(body: dict):
        values = answers(body.get("values"))
        check(values.get("unrestricted") != "Yes" or values.get("authorized") == "Yes")
        with db.session() as c:
            c.execute("BEGIN IMMEDIATE")
            if defaults(c)["version"] != body.get("version"):
                raise HTTPException(409, "Answers changed. Reload before saving.")
            c.execute("INSERT OR REPLACE INTO pilot_defaults VALUES(1,?,?)", (uuid.uuid4().hex, json.dumps(values)))
        return {"saved": True}

    @router.post("/profiles/{aid}")
    def save(aid: int, body: dict):
        fields = body.get("fields")
        try:
            validate_fields(fields)
        except ValueError:
            raise HTTPException(422, "Check the professional links.") from None
        if fields["same"]:
            fields.pop("home", None)
        for address in [fields.get("address", ""), fields.get("home") or fields.get("address", "")]:
            parsed = re.fullmatch(r"[^,]+, *[^,0-9]+, *([A-Z]{2}) +\d{5}(-\d{4})?", address)
            if not parsed or parsed[1] not in "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split():
                raise HTTPException(422, "Use street, city, two-letter US state and ZIP for each address.")
        data = dict(fields=fields)
        with db.session() as c:
            c.execute("BEGIN IMMEDIATE")
            email, generation, rev, old, resume = account(c, aid)
            if (rev or "") != body.get("revision") or email != body.get("email"):
                raise HTTPException(409, "Mailbox or profile changed. Reload before saving.")
            if old:
                check(json.loads(old)["fields"]["name"] == fields["name"])
            if body.get("source") or body.get("useAccountResume"):
                _, _, token = pilot_extract.source(c, aid)
                if token != body.get("source") or body.get("defaultsVersion") != defaults(c)["version"]:
                    raise HTTPException(409, "Profile, résumé or global answers changed. Reload and review.")
            pdf = body.get("pdf") or resume
            if body.get("useAccountResume") is True:
                stored = account_profiles.resume_bytes(c, aid)
                check(stored and not body.get("pdf"))
                pdf = base64.b64encode(stored["data"]).decode()
            check(isinstance(pdf, str) and len(pdf) <= 2_796_204)
            try:
                raw = base64.b64decode(pdf, validate=True)
                if len(raw) > 2097152 or not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-1024:]:
                    raise HTTPException(422, "Upload a complete PDF up to 2 MB.")
            except ValueError:
                raise HTTPException(422, "Invalid PDF") from None
            c.execute("INSERT OR REPLACE INTO pilot_profiles VALUES(?,?,?,?,?,?)",
                      (aid, generation, email, uuid.uuid4().hex, json.dumps(data), pdf))
        return {"saved": True}

    @router.post("/waits")
    def wait(body: dict, actor=Depends(admin)):
        key = body.get("attempt")
        check(isinstance(key, str) and re.fullmatch("[a-f0-9-]{36}", key))
        now = int(time.time())
        with db.session() as c:
            c.execute("DELETE FROM pilot_waits WHERE started<?", (now-1200,))
            if body.get("done") is True:
                c.execute("""UPDATE pilot_wait_context SET closed=1 WHERE attempt IN
                    (SELECT attempt FROM pilot_waits WHERE attempt=? AND operator=?)""", (key, actor))
            else:
                aid, employer = body.get("account"), body.get("employer")
                title, provider, posting = (body.get(k,"") for k in ("title","provider","posting"))
                check(type(aid) is int and isinstance(employer,str) and 1 <= len(employer) <= 120)
                check(isinstance(title,str) and len(title)<=200 and provider in ("","greenhouse","lever","ashby"))
                check(isinstance(posting,str) and re.fullmatch(r"[a-zA-Z0-9_-]{0,100}",posting))
                check(not re.search(r"://|[\x00-\x1f]",employer+title))
                rev = account(c, aid)[2]
                check(rev and rev == body.get("revision"))
                existing = c.execute("""SELECT operator,account_id,revision,employer,title,provider,posting
                    FROM pilot_waits LEFT JOIN pilot_wait_context USING(attempt) WHERE attempt=?""",(key,)).fetchone()
                if existing:
                    check(tuple(existing)==(actor,aid,rev,employer,title,provider,posting))
                else:
                    c.execute("INSERT INTO pilot_waits VALUES(?,?,?,?,?,?)", (key, actor, aid, rev, employer, now))
                    c.execute("INSERT INTO pilot_wait_context VALUES(?,?,?,?,0)",(key,title,provider,posting))
        return {"ok": True}

    @router.get("/waits")
    def waits(actor=Depends(admin)):
        with db.session() as c:
            c.execute("BEGIN")
            return list(verification_rows(c,actor))

    @router.get("/waits/{attempt}/message/{mid}")
    def read_mail(attempt: str, mid: int, actor=Depends(admin)):
        with db.session() as c:
            c.execute("BEGIN")
            for row in verification_rows(c,actor):
                if row["attempt"] == attempt and row["messageId"] == mid:
                    sender, subject, body = c.execute("""SELECT from_addr,subject,body_text FROM messages
                        WHERE account_id=? AND id=?""",(row["account"],mid)).fetchone()
                    return Response(f"{row['email']} · {row['employer']} · {row['title']}\n{sender}\n{subject or ''}\n\n{body or ''}",
                        media_type="text/plain",headers={"Cache-Control":"private, no-store",
                        "X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; frame-ancestors 'none'"})
        raise HTTPException(404,"Verification mail unavailable or ambiguous")

    from .pilot_sheets import attach
    attach(router, admin, account)
    app.include_router(router)
