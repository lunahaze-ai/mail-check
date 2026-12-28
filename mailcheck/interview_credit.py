"""Which bidder each interview belongs to: one answer for the dashboard, bidder management and pay.

The bidder is the one who made the application the interview came from, found with the same
evidence as "Possible job matches" on the interview. An interview is credited only when that
evidence names one bidder. When it names several, or none, the interview is left unmatched and
pays nobody.
"""
from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher
from functools import lru_cache

from . import interview_job_matches as matching
from . import interviews
from .payments import ZONE

#: Named in most invitations because they host the meeting or found the job, not because they hire.
_SERVICES = {"google", "zoom", "microsoft", "microsoft teams", "teams", "calendly", "webex", "cisco", "slack",
             "linkedin", "indeed", "greenhouse", "lever", "ashby", "workday", "apple", "outlook"}
#: Bidder management asks every 30 seconds; the sheets are searched again only this often.
REMEMBER_SECONDS = 10 * 60
REMEMBER_EVENTS = 5000

_lock = threading.Lock()
_remembered: dict = {}


# ------------------------------------------------------------------ matching

def _host(link):
    """The site of a link, lower case; empty when it has none."""
    parts = re.split(r"[/?#]", link.strip(), maxsplit=3)
    return parts[2].lower() if len(parts) > 2 else ""


def _applications(conn, account):
    """Checked job links of one account, in the shape the matcher reads."""
    return conn.execute("""SELECT r.id AS row_id,r.tab_id,r.work_date,t.account_id,t.account_label,t.archived,
        b.bidder_id,COALESCE(p.name,'Historical bidder') AS bidder_name,
        company.value AS company,role.value AS role,link.value AS link,checked.value AS checked,
        e.confirmed_at,e.detected_at
        FROM native_tabs t JOIN native_books b ON b.id=t.book_id
        LEFT JOIN bidders p ON p.id=b.bidder_id
        JOIN native_columns kc ON kc.tab_id=t.id AND kc.kind='check'
        JOIN native_columns lc ON lc.tab_id=t.id AND lc.kind='link'
        LEFT JOIN native_columns cc ON cc.tab_id=t.id AND cc.kind='company'
        LEFT JOIN native_columns rc ON rc.tab_id=t.id AND rc.kind='role'
        JOIN native_rows r ON r.tab_id=t.id
        JOIN native_cells checked ON checked.row_id=r.id AND checked.column_id=kc.id AND lower(checked.value)='true'
        JOIN native_cells link ON link.row_id=r.id AND link.column_id=lc.id AND link.value!=''
        LEFT JOIN native_cells company ON company.row_id=r.id AND company.column_id=cc.id
        LEFT JOIN native_cells role ON role.row_id=r.id AND role.column_id=rc.id
        LEFT JOIN sourcing_check_activity e ON e.row_id=r.id
        WHERE t.account_id=?""", (account,))


class _Companies:
    """The company names on an account's sheets, looked up without comparing every interview
    with every row. It never misses a name the matcher would accept (tested against it)."""

    def __init__(self, names):
        self.names = {name for name in names if name}
        self.words = max((name.count(" ") + 1 for name in self.names), default=0)
        self.by_length = defaultdict(list)
        for name in self.names:
            self.by_length[len(name)].append((name, frozenset(name)))

    def candidates(self, company, has_role, texts):
        found = {company} & self.names
        for text in texts:
            tokens = text.split()
            for size in range(1, self.words + 1):
                found.update(self.names.intersection(" ".join(tokens[i:i + size]) for i in range(len(tokens) - size + 1)))
        # Similar spelling counts only together with the role, from five letters on.
        if has_role and len(company) >= 5:
            letters = frozenset(company)
            for length in range(max(5, int(len(company) * .78)), int(len(company) * 1.28) + 2):
                spare = .12 * (len(company) + length)
                for name, own in self.by_length.get(length, ()):
                    if len(letters ^ own) <= spare and SequenceMatcher(None, company, name).quick_ratio() >= .88:
                        found.add(name)
        return found


def _decide(found):
    """The bidder named by every application that may have led to the interview, or None."""
    strong = [entry for entry in found if entry[1]["confidence"] == "strong"]
    if not strong:
        strong = [entry for entry in found if "Company differs from invitation" not in entry[1]["reasons"]] or [
            entry for entry in found if matching._company(entry[1]["company"]) not in _SERVICES]
    if len({item["bidder_id"] for _, item in strong}) > 1:
        # Several bidders: only clearly better evidence (a job link, the role) settles it.
        top = max(rank[0] for rank, _ in strong)
        strong = [entry for entry in strong if entry[0][0] == top]
    bidders = {item["bidder_id"] for _, item in strong}
    return bidders.pop() if len(bidders) == 1 else None


def _match(conn, wanted):
    """{event id: bidder id or None} for ``wanted`` = [(event, sources)]."""
    ready, by_account = {}, defaultdict(list)
    for event, sources in wanted:
        scoped = defaultdict(list)
        for source in sources:
            scoped[source["account_id"]].append(matching._evidence(conn, event, source))
        ready[event["id"]] = []
        for account, evidence in scoped.items():
            by_account[account].append((event["id"], matching.subject(event), evidence))
    normal = lru_cache(maxsize=None)(matching._company)
    for account, asked in by_account.items():
        by_company, by_host = defaultdict(list), defaultdict(list)
        hosts = {_host(url) for _, _, evidence in asked for item in evidence for url in item["urls"]}
        for record in _applications(conn, account):
            by_company[normal(record["company"] or "")].append(record)
            if hosts and (host := _host(record["link"])) in hosts:
                by_host[host].append(record)
        companies = _Companies(by_company)
        for identity, subject, evidence in asked:
            found = companies.candidates(subject[0], bool(subject[1]), [item["text"] for item in evidence])
            rows = {row["row_id"]: row for name in found for row in by_company[name]}
            for host in {_host(url) for item in evidence for url in item["urls"]}:
                rows.update((row["row_id"], row) for row in by_host.get(host, ()))
            ready[identity].extend(entry for row in rows.values()
                                   if (entry := matching.judge(subject, evidence, dict(row))) is not None)
    return {key: _decide(found) for key, found in ready.items()}


def credits(conn, events) -> dict[int, int | None]:
    """{event id: bidder id, or None when the bidder is unclear} for calendar events."""
    events = [event for event in events if event.get("id")]
    if not events:
        return {}
    sources = interviews.event_sources_many(conn, [event["id"] for event in events])
    database = conn.execute("PRAGMA database_list").fetchone()[2]
    now, known, missing = time.monotonic(), {}, []
    for event in events:
        active = [s for s in sources[event["id"]] if s["account_enabled"] and s["calendar_present"]]
        key = (database, event["id"], event.get("company"), event.get("role"), event.get("start_at"),
               tuple(sorted(s["id"] for s in active)))
        with _lock:
            saved = _remembered.get(key) if database else None
        if saved and now < saved[0]:
            known[event["id"]] = saved[1]
        else:
            missing.append((key, event, active))
    if missing:
        found = _match(conn, [(event, active) for _, event, active in missing])
        with _lock:
            if len(_remembered) > REMEMBER_EVENTS:
                _remembered.clear()
            for key, event, _ in missing:
                known[event["id"]] = found[event["id"]]
                if database:
                    _remembered[key] = (now + REMEMBER_SECONDS, found[event["id"]])
    return known


# ------------------------------------------------------------------ periods

def credited_interviews(conn, first: date, last: date) -> list[tuple[int | None, str]]:
    """(bidder id or None, day) of every interview on the calendar from ``first`` to ``last`` (Chicago days), once each,
    without cancelled ones: the same interviews the dashboard counts."""
    lower = datetime.combine(first, datetime.min.time(), ZONE).astimezone(timezone.utc)
    upper = datetime.combine(last + timedelta(days=1), datetime.min.time(), ZONE).astimezone(timezone.utc)
    events = [event for event in interviews.list_events(conn, since=lower, until=upper)
              if event["status"] != "Cancelled"]
    found = credits(conn, events)
    return [(found[event["id"]], interviews._utc(event["start_at"]).astimezone(ZONE).date().isoformat())
            for event in events]


def interview_pay(rate, count: int) -> int:
    """Cents for ``count`` interviews; no rate means interviews are not paid."""
    if rate is None:
        return 0
    return int((Decimal(str(rate)) * count).quantize(Decimal(".01"), rounding=ROUND_HALF_UP) * 100)
