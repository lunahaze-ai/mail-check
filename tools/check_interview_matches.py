"""How well interviews are matched to bidders: numbers only, read-only, no names, emails or links."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mailcheck import config, interview_credit, interviews, payments


def report(database, *, first, last):
    lower, upper = (datetime.combine(day, datetime.min.time(), payments.ZONE).astimezone(timezone.utc)
                    for day in (first, last + timedelta(days=1)))
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        events = [event for event in interviews.list_events(conn, since=lower, until=upper) if event["status"] != "Cancelled"]
        found = list(interview_credit.explain(conn, events).values())
    matched = Counter(why for bidder, why in found if bidder is not None)
    unmatched = Counter(why for bidder, why in found if bidder is None)
    lines = [f"{first} to {last}", f"Interviews: {len(found)}"]
    for label, counts in (("Matched to a bidder", matched), ("Not matched", unmatched)):
        total = sum(counts.values())
        lines.append(f"{label}: {total} ({round(100 * total / len(found)) if found else 0}%)")
        lines += [f"  {why}: {count}" for why, count in counts.most_common()]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", help="Defaults to this computer's OfferPath database.")
    parser.add_argument("--weeks", type=int, default=12)
    options = parser.parse_args()
    last = payments.monday(payments.today()) + timedelta(days=6)
    print(report(options.database or config.db_path(), first=last - timedelta(days=7 * options.weeks - 1), last=last))


if __name__ == "__main__":
    main()
