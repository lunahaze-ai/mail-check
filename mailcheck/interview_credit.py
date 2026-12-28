"""Which bidder each interview belongs to: one answer for the dashboard, bidder management and pay.

The bidder is the one who made the application the interview came from. Every application of the
interview's profiles is scored on how well it explains the interview (job posting, company, role);
the best score wins. Three kinds of application are known:

* checked links on the bidders' sheets,
* completed links whose rows aged out after 30 days (interviews often come later than that),
* confirmation emails that belong to no checked link, on days when one bidder had the profile.

When the best evidence names several bidders and nothing separates them, the interview is left
unmatched and pays nobody: a wrong bidder is worse than none. Later rounds follow the round of the
same process whose bidder is known.
"""
from __future__ import annotations

import re
import threading
import time
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher
from functools import lru_cache

from . import db
from . import interview_job_matches as matching
from . import interviews
from . import pipeline_engine as pipeline
from .confirmation_counts import receipt_references
from .interview_processes import organization_domains
from .payments import ZONE
from .sourcing_fallbacks import _references
from .sourcing_postings import posting_key, specification

#: Named in most invitations because they host the meeting or found the job, not because they hire.
_SERVICES = {"google", "zoom", "microsoft", "microsoft teams", "teams", "calendly", "webex", "cisco", "slack",
             "linkedin", "indeed", "greenhouse", "lever", "ashby", "workday", "apple", "outlook", "gmail", "yahoo", "hotmail"}
#: Companies can have these names, but in an invitation they are ordinary words.
_ORDINARY = {"remote", "interview", "meeting", "call", "video", "phone", "team", "hiring", "talent", "career", "careers",
             "people", "engineering", "engineer", "software", "technology", "recruiter", "recruiting", "match", "signal",
             "level", "notion", "square", "ramp", "block", "chime", "data", "cloud", "google meet", "link", "join",
             "online", "virtual", "schedule", "calendar", "invitation", "work", "role", "position", "company", "next"}
_DOMAIN_NOISE = {"co", "com", "org", "net", "ac", "gov", "edu"}
#: An application older than this gives way to a newer one that explains the interview equally well.
STALE_DAYS = 180
#: Rounds of one hiring process, and the invitation emails before one, are this close together.
PROCESS_DAYS = 120
INVITE_DAYS = 60
#: Bidder management asks every 30 seconds; the sheets are searched again only this often.
REMEMBER_SECONDS = 10 * 60
REMEMBER_EVENTS = 5000

_lock = threading.Lock()
_remembered: dict = {}


# ------------------------------------------------------------------ names

@lru_cache(maxsize=50_000)
def _name(value):
    """A company as compared: lower case, without legal endings; empty when it names nobody."""
    words = matching._company(value).split()
    if words[:1] == ["the"]:
        words = words[1:]
    name = " ".join(words)
    if name in matching._GENERIC_COMPANY or name in pipeline.UNKNOWN_COMPANIES:
        return ""
    return name


def _employer(value):
    """The company of an interview; empty when only the meeting's title was known."""
    name = _name(value)
    return "" if set(name.split()) & pipeline.MEETING_TITLE_WORDS else name


_role = lru_cache(maxsize=50_000)(pipeline.role_clean)


def _role_level(wanted, own, text):
    """3 same role, 2 related, 1 not known, 0 a different role."""
    if not wanted or not own:
        return 2 if len(own.split()) > 1 and f" {own} " in text else 1
    if wanted == own:
        return 3
    if pipeline.roles_related(wanted, own):
        return 2
    a, b = set(wanted.split()) - matching._GENERIC, set(own.split()) - matching._GENERIC
    special_a, special_b = a - matching._BROAD_ROLE, b - matching._BROAD_ROLE
    if a & b and len(a & b) / min(len(a), len(b)) >= .5 and (not special_a or not special_b or special_a & special_b):
        return 2
    return 0


def _domain_names(domains):
    """Compact names an employer's email domain may stand for: ``careers.acme-labs.com`` -> ``acmelabs``."""
    names = set()
    for domain in domains:
        parts = domain.split(".")
        while len(parts) > 1 and (len(parts[-1]) == 2 or parts[-1] in _DOMAIN_NOISE) and parts[-2] in _DOMAIN_NOISE:
            parts.pop()
        if len(parts) < 2:
            continue
        label = parts[-2].replace("-", "")
        names |= {label, label + parts[-1], re.sub(r"^(?:get|join|try)(?=.{4})", "", label), re.sub(r"(?<=.{4})(?:hq|inc|corp)$", "", label)}
    return {name for name in names if len(name) >= 3 and name not in _SERVICES}


def _host(link):
    """The site of a link, lower case; empty when it has none."""
    parts = re.split(r"[/?#]", (link or "").strip(), maxsplit=3)
    host = parts[2].lower() if len(parts) > 2 else ""
    return "boards.greenhouse.io" if host == "job-boards.greenhouse.io" else host


def _postings(link):
    """Every form under which one job link may be written again."""
    return {key for key in (posting_key(link), matching._safe_url(link)) if key}


# ------------------------------------------------------------------ applications

class _Application:
    __slots__ = ("bidder", "link", "names", "roles", "refs", "day", "sheet")

    def __init__(self, bidder, link, companies, roles, refs, days, sheet):
        self.bidder, self.link, self.refs, self.sheet = bidder, link or "", refs, sheet
        self.names = {name for value in companies if value and (name := _name(value))}
        self.roles = {role for value in roles if value and (role := _role(value))}
        self.day = min((day for value in days if value and (day := matching._date(value))), default=None)


def _applications(conn, account):
    """Everything known to have been applied for with one profile."""
    receipt = """LEFT JOIN sourcing_check_activity e ON e.row_id={row}
        LEFT JOIN application_receipts ack ON ack.account_id=t.account_id AND ack.message_id=e.message_id AND ack.category='application_ack'"""
    fields = """e.confirmed_at,e.detected_at,ack.company AS ack_company,ack.role AS ack_role,
        ack.job_refs"""
    live = f"""SELECT b.bidder_id,r.work_date,company.value AS company,role.value AS role,link.value AS link,{fields}
        FROM native_tabs t JOIN native_books b ON b.id=t.book_id
        JOIN native_columns kc ON kc.tab_id=t.id AND kc.kind='check'
        JOIN native_columns lc ON lc.tab_id=t.id AND lc.kind='link'
        LEFT JOIN native_columns cc ON cc.tab_id=t.id AND cc.kind='company'
        LEFT JOIN native_columns rc ON rc.tab_id=t.id AND rc.kind='role'
        JOIN native_rows r ON r.tab_id=t.id
        JOIN native_cells checked ON checked.row_id=r.id AND checked.column_id=kc.id AND lower(checked.value)='true'
        JOIN native_cells link ON link.row_id=r.id AND link.column_id=lc.id AND trim(link.value)!=''
        LEFT JOIN native_cells company ON company.row_id=r.id AND company.column_id=cc.id
        LEFT JOIN native_cells role ON role.row_id=r.id AND role.column_id=rc.id
        {receipt.format(row='r.id')} WHERE t.account_id=?"""
    aged = f"""SELECT b.bidder_id,k.work_date,c.company,c.role,c.link,{fields}
        FROM sourcing_retained_completions k JOIN native_tabs t ON t.id=k.tab_id JOIN native_books b ON b.id=t.book_id
        LEFT JOIN sourcing_retained_companies c ON c.row_id=k.row_id
        {receipt.format(row='k.row_id')} WHERE t.account_id=?"""
    # Rows somebody deleted: the confirmation is still recorded for the bidder it was matched to.
    deleted = """SELECT e.bidder_id,e.work_date,NULL AS company,NULL AS role,NULL AS link,e.confirmed_at,e.detected_at,
        ack.company AS ack_company,ack.role AS ack_role,ack.job_refs
        FROM sourcing_check_activity e JOIN application_receipts ack ON ack.account_id=e.account_id
          AND ack.message_id=e.message_id AND ack.category='application_ack'
        WHERE e.account_id=? AND NOT EXISTS (SELECT 1 FROM native_rows r WHERE r.id=e.row_id)
          AND NOT EXISTS (SELECT 1 FROM sourcing_retained_completions k WHERE k.row_id=e.row_id)"""
    found = [_Application(row["bidder_id"], row["link"], (row["company"], row["ack_company"]), (row["role"], row["ack_role"]),
                          receipt_references(row["job_refs"]),
                          # The sheet's day is when the link was assigned; the confirmation says when it was used.
                          (row["confirmed_at"],) if row["confirmed_at"] else (row["work_date"], row["detected_at"]), True)
             for sql in (live, aged, deleted) for row in conn.execute(sql, (account,))]
    # Emails of applications nobody has on a sheet belong to the bidder who had the profile that day.
    assigned = conn.execute("SELECT bidder_id,start_date,end_date FROM bidder_assignments WHERE account_id=?", (account,)).fetchall()
    owners = {}
    for row in conn.execute("""SELECT r.received_at,r.company,r.role,r.job_refs FROM application_receipts r
            WHERE r.account_id=? AND r.category='application_ack' AND NOT EXISTS (
              SELECT 1 FROM sourcing_check_activity e WHERE e.account_id=r.account_id AND e.message_id=r.message_id
              AND NOT EXISTS (SELECT 1 FROM native_cells c JOIN native_columns k ON k.id=c.column_id AND k.kind='check'
                WHERE c.row_id=e.row_id AND lower(c.value)!='true'))""",
                            (account,)) if assigned else ():
        day = matching._date(row["received_at"])
        if day is None:
            continue
        if day not in owners:
            key = day.isoformat()
            owners[day] = {a["bidder_id"] for a in assigned if a["start_date"] <= key and (not a["end_date"] or a["end_date"] >= key)}
        if len(owners[day]) == 1:
            found.append(_Application(next(iter(owners[day])), "", (row["company"],), (row["role"],),
                                      receipt_references(row["job_refs"]), (row["received_at"],), False))
    return found


class _Index:
    """Finds the applications worth scoring without comparing every interview with every row."""

    def __init__(self, applications):
        self.by_name, self.by_compact, self.by_host = defaultdict(list), defaultdict(set), defaultdict(list)
        self.by_ref, self.by_length = defaultdict(list), defaultdict(list)
        for item in applications:
            for name in item.names:
                self.by_name[name].append(item)
            for ref in item.refs:
                self.by_ref[ref].append(item)
            if host := _host(item.link):
                self.by_host[host].append(item)
        for name in self.by_name:
            self.by_compact[pipeline._compact(name)].add(name)
            self.by_length[len(name)].append((name, frozenset(name)))
        self.sorted = sorted(self.by_name)
        self.words = max((name.count(" ") + 1 for name in self.by_name), default=0)

    def exact(self, company):
        return set(self.by_compact.get(pipeline._compact(company), ())) if company else set()

    def related(self, company):
        """Names that extend this one or that it extends ("plaud" / "plaud ai")."""
        words, found = company.split(), set()
        for size in range(1, len(words)):
            short = " ".join(words[:size])
            if short in self.by_name and pipeline._prefixed(short, company):
                found.add(short)
        start = company + " "
        for name in self.sorted[bisect_left(self.sorted, start):]:
            if not name.startswith(start):
                break
            if pipeline._prefixed(company, name):
                found.add(name)
        return found

    def misspelled(self, company):
        if len(company) < 5:
            return set()
        letters, found = frozenset(company), set()
        for length in range(max(5, int(len(company) * .78)), int(len(company) * 1.28) + 2):
            for name, own in self.by_length.get(length, ()):
                if len(letters ^ own) <= .12 * (len(company) + length):
                    compared = SequenceMatcher(None, company, name)
                    if compared.quick_ratio() >= .88 and compared.ratio() >= .88:
                        found.add(name)
        return found

    def mentioned(self, text):
        tokens, found = text.split(), set()
        for size in range(1, self.words + 1):
            found.update(name for i in range(len(tokens) - size + 1) if (name := " ".join(tokens[i:i + size])) in self.by_name)
        return {name for name in found if len(name) >= 3 and name not in _SERVICES and not set(name.split()) <= _ORDINARY}


# ------------------------------------------------------------------ interviews

class _Wanted:
    """What one interview, as seen from one profile, says about the application behind it."""

    def __init__(self, conn, event, sources, invites, own_emails):
        evidence = [matching._evidence(conn, event, source) for source in sources]
        self.company, self.role = _employer(event.get("company")), _role(event.get("role") or "")
        self.cutoff = max(item["cutoff"] for item in evidence)
        self.text = " ".join(item["text"] for item in evidence)
        participants = event.get("participants") or []
        people = [*(participants if isinstance(participants, list) else []), event.get("organizer_email"),
                  *(pipeline.email_address(s.get("source_sender")) for s in sources)]
        # Only what names the meeting, not the invitation's whole text.
        self.title = matching._normal(" | ".join(str(value or "") for value in (
            event.get("company"), *(s.get("source_subject") for s in sources))))
        # "Interview with Morgan Lee" does not name a company called Morgan.
        self.people = set(matching._normal(" ".join(str(value or "") for value in (
            event.get("organizer_name"), *(event.get("interviewers") or ()), *(s.get("account_label") for s in sources)))).split())
        self.domains = _domain_names(domain for domain in organization_domains(people, None, own_emails=own_emails)
                                     if pipeline._employer_host("x@" + domain))
        self.urls = {url for item in evidence for url in item["urls"]}
        self.refs = {ref.casefold() for item in evidence for ref in _references({"subject": item["raw"]})
                     if len(ref) >= 5 and not ref.startswith("http")}
        own = {s["external_message_id"] for s in sources}
        about = [row for row in invites if row["message_id"] in own or self.company and row["day"] and
                 self.cutoff - timedelta(days=INVITE_DAYS) <= row["day"] <= (matching._date(event.get("start_at")) or self.cutoff)
                 and pipeline.companies_related(self.company, row["name"])]
        roles = {row["role"] for row in about if row["role"]}
        if not self.role and len(roles) == 1:
            self.role, = roles
        # An invitation for another job at the company says nothing about this one.
        if self.role or len(roles) < 2:
            self.refs.update(ref for row in about if _role_level(self.role, row["role"], "") for ref in row["refs"] if len(ref) >= 5)


def _scores(index, wanted):
    """[(score, application)] for every application that may have led to the interview."""
    best = {}

    def offer(items, scale):
        for item in items:
            if item.day and item.day > wanted.cutoff:
                continue
            level = max((_role_level(wanted.role, role, wanted.text) for role in item.roles), default=1)
            score = scale[level]
            # Without any date only the company and role together are convincing.
            if score and (item.day or score >= 80) and score > best.get(id(item), (0,))[0]:
                best[id(item)] = (score, item)

    def named(names):
        return [item for name in names for item in index.by_name[name]]

    keys = {key for url in wanted.urls for key in _postings(url)}
    posted = [item for host in {_host(url) for url in wanted.urls} for item in index.by_host.get(host, ()) if _postings(item.link) & keys]
    offer(posted, (100,) * 4)

    exact = index.exact(wanted.company)
    domain = {name for compact in wanted.domains for name in index.by_compact.get(compact, ())}
    if not wanted.company:
        exact |= domain
    same = named(exact)
    #        different role, unknown, related, same
    offer(same, (40, 60, 80, 90))
    if wanted.company:
        related = named(index.related(wanted.company))
        offer(related, (0, 35, 65, 70))
        similar = named(index.misspelled(wanted.company))
        offer(similar, (0, 0, 65, 70))
        same = same + related + similar
        # An agency or employer that writes under another name than the invitation gives.
        offer(named(domain), (0, 30, 50, 55))
    if wanted.refs:
        # Job numbers repeat between employers, so they count only within the company.
        numbered = {id(item): item for ref in wanted.refs for item in index.by_ref.get(ref, ())}
        ours = {id(item) for item in same}
        offer([item for key, item in numbered.items() if key in ours or not wanted.company], (100,) * 4)
        offer([item for item in same if item.link and (spec := specification(item.link)) and spec[2].casefold() in wanted.refs], (100,) * 4)
    def mentioned(text):
        return named(name for name in index.mentioned(text) if name not in wanted.people)

    offer(mentioned(wanted.title), (0, 30, 50, 55))
    if not wanted.company:
        offer(mentioned(wanted.text), (0, 15, 25, 25))
    return list(best.values())


def _decide(found, cutoff):
    """(bidder id or None, why) from scored applications: the best evidence has to name one bidder."""
    if not found:
        return None, "no application found"
    # A bidder's own checked link outranks an email credited through the profile's assignment.
    top = max((score, item.sheet) for score, item in found)
    best = [item for score, item in found if (score, item.sheet) == top]
    # A missing confirmation email says nothing (many employers send none), so it separates nobody.
    best = [item for item in best if item.day and (cutoff - item.day).days <= STALE_DAYS] or best
    bidders = {item.bidder for item in best}
    if len(bidders) > 1:
        return None, "several bidders applied"
    score = top[0]
    return bidders.pop(), ("job posting" if score == 100 else "company and role" if score >= 65 else
                           "company" if score in (35, 40, 60) else "named in the invitation")


def _match(conn, wanted):
    """{event id: (bidder id or None, why)} for ``wanted`` = [(event, sources)], each interview on its own."""
    by_account, found, cutoffs = defaultdict(list), {}, {}
    for event, sources in wanted:
        found[event["id"]] = []
        scoped = defaultdict(list)
        for source in sources:
            scoped[source["account_id"]].append(source)
        for account, own in scoped.items():
            by_account[account].append((event, own))
    own_emails = {account.email for account in db.list_accounts(conn)} if by_account else set()
    for account, asked in by_account.items():
        index = _Index(_applications(conn, account))
        invites = [{"message_id": row["message_id"], "day": matching._date(row["received_at"]), "name": _employer(row["company"]),
                    "role": _role(row["role"] or ""), "refs": receipt_references(row["job_refs"])}
                   for row in conn.execute("""SELECT message_id,received_at,company,role,job_refs FROM application_receipts
                       WHERE account_id=? AND category='interview_invite'""", (account,))]
        for event, sources in asked:
            subject = _Wanted(conn, event, sources, invites, own_emails)
            found[event["id"]].extend(_scores(index, subject))
            cutoffs[event["id"]] = max(subject.cutoff, cutoffs.get(event["id"], subject.cutoff))
    return {key: _decide(entries, cutoffs.get(key)) for key, entries in found.items()}


def _active(sources):
    return [s for s in sources if s["account_enabled"] and s["calendar_present"]]


def _same_process(event, sources, other, others):
    """Two interviews of one hiring process: one email conversation, or one company without different roles."""
    accounts = {s["account_id"] for s in sources} & {s["account_id"] for s in others}
    if not accounts or not event.get("start_at") or not other.get("start_at"):
        return False
    if abs(interviews._utc(event["start_at"]) - interviews._utc(other["start_at"])) > timedelta(days=PROCESS_DAYS):
        return False
    threads = [{(s["account_id"], s["thread_id"]) for s in side if s["thread_id"]} for side in (sources, others)]
    if threads[0] & threads[1]:
        return True
    a, b = _employer(event.get("company")), _employer(other.get("company"))
    return bool(a and pipeline._compact(a) == pipeline._compact(b)
                and _role_level(_role(event.get("role") or ""), _role(other.get("role") or ""), ""))


def _follow(conn, unclear, decided):
    """Bidders of ``unclear`` = [(event, sources)] taken from the other rounds of the same process."""
    starts = [interviews._utc(event["start_at"]) for event, _ in unclear if event.get("start_at")]
    if not starts:
        return {}
    span = timedelta(days=PROCESS_DAYS, seconds=1)
    around = interviews.list_events(conn, since=min(starts) - span, until=max(starts) + span)
    sources = interviews.event_sources_many(conn, [event["id"] for event in around])
    rounds = {}
    for event, own in unclear:
        rounds[event["id"]] = [other for other in around if other["id"] != event["id"]
                               and _same_process(event, own, other, _active(sources[other["id"]]))]
    known = dict(decided)
    asked = {other["id"]: other for others in rounds.values() for other in others if other["id"] not in known}
    known.update(_match(conn, [(event, _active(sources[key])) for key, event in asked.items()]) if asked else {})
    result, start = {}, {event["id"]: interviews._utc(event["start_at"]) for event in around}
    for key, others in rounds.items():
        # Without any application of its own, a round follows earlier ones only: a later round may come
        # from an application made after it. A mere mention is too little to pass on.
        tied = decided[key][1] == "several bidders applied"
        bidders = {known[other["id"]][0] for other in others if known[other["id"]][1] != "named in the invitation"
                   and (tied or key in start and start[other["id"]] <= start[key])} - {None}
        if len(bidders) == 1:
            result[key] = (bidders.pop(), "another round")
    return result


def explain(conn, events) -> dict[int, tuple[int | None, str]]:
    """{event id: (bidder id or None, why)} for calendar events, always worked out afresh."""
    events = [event for event in events if event.get("id")]
    sources = interviews.event_sources_many(conn, [event["id"] for event in events])
    wanted = [(event, _active(sources[event["id"]])) for event in events]
    decided = _match(conn, wanted)
    decided.update(_follow(conn, [entry for entry in wanted if decided[entry[0]["id"]][0] is None], decided))
    return decided


def credits(conn, events) -> dict[int, int | None]:
    """{event id: bidder id, or None when the bidder is unclear} for calendar events."""
    return {key: bidder for key, (bidder, _) in _recent(conn, events).items()}


def _recent(conn, events):
    """``explain`` with answers kept for a few minutes."""
    events = [event for event in events if event.get("id")]
    database = conn.execute("PRAGMA database_list").fetchone()[2]
    now, known, missing = time.monotonic(), {}, []
    for event in events:
        key = (database, event["id"], event.get("updated_at"), event.get("company"), event.get("role"), event.get("start_at"))
        with _lock:
            saved = _remembered.get(key) if database else None
        if saved and now < saved[0]:
            known[event["id"]] = saved[1]
        else:
            missing.append((key, event))
    if missing:
        found = explain(conn, [event for _, event in missing])
        with _lock:
            if len(_remembered) > REMEMBER_EVENTS:
                _remembered.clear()
            for key, event in missing:
                known[event["id"]] = found[event["id"]]
                if database:
                    _remembered[key] = (now + REMEMBER_SECONDS, found[event["id"]])
    return known


# ------------------------------------------------------------------ periods

def credited_interviews(conn, first: date, last: date) -> list[tuple[int | None, str, str]]:
    """(bidder id or None, day, why) of every interview on the calendar from ``first`` to ``last`` (Chicago days), once each,
    without cancelled ones: the same interviews the dashboard counts."""
    lower = datetime.combine(first, datetime.min.time(), ZONE).astimezone(timezone.utc)
    upper = datetime.combine(last + timedelta(days=1), datetime.min.time(), ZONE).astimezone(timezone.utc)
    events = [event for event in interviews.list_events(conn, since=lower, until=upper)
              if event["status"] != "Cancelled"]
    found = _recent(conn, events)
    return [(found[event["id"]][0], interviews._utc(event["start_at"]).astimezone(ZONE).date().isoformat(), found[event["id"]][1])
            for event in events]


def interview_pay(rate, count: int) -> int:
    """Cents for ``count`` interviews; no rate means interviews are not paid."""
    if rate is None:
        return 0
    return int((Decimal(str(rate)) * count).quantize(Decimal(".01"), rounding=ROUND_HALF_UP) * 100)
