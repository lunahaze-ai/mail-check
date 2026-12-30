"""Interviews credited to the bidder who applied: matching, pay and the dashboard split."""
from datetime import date, datetime, timedelta, timezone

import pytest

from mailcheck import config, dashboard_metrics, db, interview_credit, payments
from mailcheck.web.app import create_app
from tests.web_client import TestClient

WEEK = date(2026, 11, 30)  # Monday; closed before TODAY
TODAY = date(2026, 12, 9)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    path = tmp_path / "mail.db"
    for name, value in (("db_path", path), ("config_dir", tmp_path), ("config_path", tmp_path / "config.toml")):
        monkeypatch.setattr(config, name, lambda value=value: value)
    monkeypatch.setattr(payments, "today", lambda: TODAY)
    interview_credit._remembered.clear()
    conn = db.connect(path)
    for index, name in enumerate(("Alex", "Blair"), 1):
        aid = db.add_account(conn, label=f"Profile {index}", email=f"p{index}@example.test")
        conn.execute("INSERT INTO bidders(id,name,created_at,pay_per_bid,adjustment_percent) VALUES(?,?,'2026-01-01','0.05','20')", (index, name))
        conn.execute("INSERT INTO native_books(id,bidder_id,title) VALUES(?,?,'Applications')", (index, index))
        conn.execute("INSERT INTO bidder_assignments(bidder_id,account_id,account_label,start_date) VALUES(?,1,'Profile 1','2026-11-01')", (index,))
        conn.execute("INSERT INTO native_tabs(id,book_id,account_id,account_label,title,updated_at) VALUES(?,?,1,'Profile 1','Jobs',0)", (index, index))
        for position, kind in enumerate(("company", "role", "link", "check")):
            conn.execute("INSERT INTO native_columns(id,tab_id,position,title,kind) VALUES(?,?,?,?,?)", (f"{index}-{kind}", index, position, kind, kind))
        assert aid == index
    conn.commit()
    yield conn
    conn.close()


def applied(conn, bidder, company, role="Backend Engineer", checked="true", day="2026-11-20", link=None):
    key = f"{bidder}-{company}-{role}-{day}"
    conn.execute("INSERT INTO native_rows(id,tab_id,position,work_date) VALUES(?,?,0,?)", (key, bidder, day))
    for kind, value in (("company", company), ("role", role), ("link", link or f"https://jobs.example.test/{key.replace(' ', '-')}"), ("check", checked)):
        conn.execute("INSERT INTO native_cells(row_id,column_id,value) VALUES(?,?,?)", (key, f"{bidder}-{kind}", value))
    conn.commit()


def interview(conn, company, start="2026-12-01T16:00:00+00:00", role="Backend Engineer", accounts=(1,), status="Scheduled", subject=""):
    event = conn.execute("""INSERT INTO interview_events(company,role,status,start_at,needs_review,created_at,updated_at)
        VALUES(?,?,?,?,0,'2026-01-01','2026-01-01')""", (company, role, status, start)).lastrowid
    for account in accounts:
        conn.execute("INSERT INTO interview_sources(event_id,account_id,external_message_id,source_subject) VALUES(?,?,?,?)", (event, account, f"m{event}-{account}", subject))
    conn.commit()
    return event


def owners(conn):
    from mailcheck import interviews
    return interview_credit.credits(conn, interviews.list_events(conn))


def week(conn, monday=WEEK):
    return interview_credit.credited_interviews(conn, monday, monday + timedelta(days=6))


def test_the_bidder_who_applied_gets_the_interview(conn):
    applied(conn, 1, "Acme")
    applied(conn, 2, "Globex")
    applied(conn, 2, "Initech", checked="false")
    first, second = interview(conn, "Acme Inc"), interview(conn, "Globex")
    unchecked, unknown = interview(conn, "Initech"), interview(conn, "Umbrella")
    found = owners(conn)
    assert found[first] == 1
    assert found[second] == 2
    # A saved but unchecked link is not an application.
    assert found[unchecked] is None and found[unknown] is None


def test_two_possible_bidders_are_left_unmatched_unless_the_evidence_is_better(conn):
    applied(conn, 1, "Acme")
    applied(conn, 2, "Acme")
    applied(conn, 1, "Globex", link="https://jobs.example.test/42")
    applied(conn, 2, "Globex")
    tie = interview(conn, "Acme")
    linked = interview(conn, "Globex", subject="Your interview https://jobs.example.test/42")
    found = owners(conn)
    assert found[tie] is None
    assert found[linked] == 1


def test_weak_evidence_is_enough_but_a_meeting_service_is_not_an_employer(conn):
    applied(conn, 1, "Hooli")
    applied(conn, 2, "Google")
    named = interview(conn, "Intro call", role=None, subject="Intro call with Hooli")
    service = interview(conn, "Recruiter chat", role=None, subject="Join with Google Meet")
    found = owners(conn)
    assert found[named] == 1
    assert found[service] is None


def test_an_application_after_the_interview_does_not_count(conn):
    applied(conn, 1, "Acme", day="2026-12-05")
    event = interview(conn, "Acme")
    assert owners(conn)[event] is None


def confirmed(conn, bidder, key, message, received, company="", role="", refs="[]"):
    """The confirmation email of one checked link."""
    ack(conn, message, received, company, role, refs)
    conn.execute("""INSERT INTO sourcing_check_activity(row_id,bidder_id,account_id,detected_at,source,confirmed_at,message_id)
        VALUES(?,?,1,?,'confirmation',?,?) ON CONFLICT(row_id) DO UPDATE SET confirmed_at=excluded.confirmed_at,message_id=excluded.message_id""",
        (key, bidder, received, received, message))
    conn.commit()


def ack(conn, message, received, company="", role="", refs="[]", category="application_ack", account=1):
    conn.execute("INSERT INTO application_receipts(account_id,message_id,received_at,category,company,role,job_refs) VALUES(?,?,?,?,?,?,?)",
                 (account, message, received, category, company, role, refs))
    conn.commit()


def owner(conn, *args, **kwargs):
    interview_credit._remembered.clear()
    event = interview(conn, *args, **kwargs)
    return owners(conn)[event]


def test_an_interview_months_later_still_finds_a_link_that_aged_out(conn):
    from mailcheck.link_history import expire_links
    applied(conn, 1, "Acme", link="https://boards.greenhouse.io/acme/jobs/4455667", day="2026-10-01")
    applied(conn, 2, "Acme", role="Data Analyst", day="2026-10-01")
    applied(conn, 2, "Globex", checked="false", day="2026-10-01")
    conn.execute("UPDATE native_rows SET created_at=1")
    conn.commit()
    assert expire_links(conn) == 3
    assert tuple(conn.execute("SELECT company,role,link FROM sourcing_retained_companies WHERE row_id LIKE '1-%'").fetchone()) == (
        "Acme", "Backend Engineer", "https://boards.greenhouse.io/acme/jobs/4455667")
    assert owner(conn, "Acme") == 1
    assert owner(conn, "Acme", role="Data Analyst") == 2
    assert owner(conn, "Acme", role=None, subject="Chat https://job-boards.greenhouse.io/acme/jobs/4455667?gh_src=x") == 1
    assert owner(conn, "Globex") is None


def test_a_link_that_aged_out_before_roles_were_kept_uses_its_confirmation_email(conn):
    conn.execute("INSERT INTO sourcing_retained_completions VALUES('old',2,'2026-10-01')")
    confirmed(conn, 2, "old", "ack-1", "2026-10-01T15:00:00+00:00", "Acme", "Backend Engineer")
    applied(conn, 1, "Acme", role="Data Analyst")
    assert owner(conn, "Acme") == 2


@pytest.mark.parametrize("role", ["Phone Screen", "Technical interview", "Platform Developer", None])
def test_a_stage_name_or_other_job_title_does_not_hide_the_only_applicant(conn, role):
    applied(conn, 1, "Acme")
    assert owner(conn, "Acme", role=role) == 1


def test_the_role_separates_two_bidders_at_one_company(conn):
    applied(conn, 1, "Acme", role="Senior Frontend Engineer")
    applied(conn, 2, "Acme", role="Data Scientist")
    assert owner(conn, "Acme", role="Frontend Engineer") == 1
    assert owner(conn, "Acme", role="Data Scientist") == 2
    assert owner(conn, "Acme", role="Recruiter Screen") is None
    # The invitation email names the job the calendar event leaves out.
    ack(conn, "invite", "2026-11-28T15:00:00+00:00", "Acme", "Data Scientist", category="interview_invite")
    assert owner(conn, "Acme", role="Recruiter Screen") == 2


def test_the_employers_name_in_the_confirmation_email_counts(conn):
    applied(conn, 1, "Unknown")
    confirmed(conn, 1, "1-Unknown-Backend Engineer-2026-11-20", "a", "2026-11-20T18:00:00+00:00", "Acme Robotics", "Backend Engineer")
    assert owner(conn, "Acme Robotics") == 1


def test_an_application_confirmed_after_the_interview_did_not_lead_to_it(conn):
    applied(conn, 1, "Acme")
    confirmed(conn, 1, "1-Acme-Backend Engineer-2026-11-20", "late", "2026-12-04T18:00:00+00:00", "Acme", "Backend Engineer")
    assert owner(conn, "Acme") is None


def test_a_missing_confirmation_email_does_not_decide_between_bidders(conn):
    applied(conn, 1, "Acme")
    applied(conn, 2, "Acme")
    assert owner(conn, "Acme") is None
    confirmed(conn, 2, "2-Acme-Backend Engineer-2026-11-20", "a", "2026-11-20T18:00:00+00:00", "Acme", "Backend Engineer")
    assert owner(conn, "Acme") is None


def test_a_recent_application_beats_one_from_long_ago(conn):
    applied(conn, 1, "Acme", day="2026-02-01")
    applied(conn, 2, "Acme")
    assert owner(conn, "Acme") == 2


def test_an_email_without_a_link_goes_to_the_only_bidder_on_the_profile(conn):
    ack(conn, "a", "2026-11-20T18:00:00+00:00", "Acme", "Backend Engineer")
    assert owner(conn, "Acme") is None  # two bidders had the profile
    conn.execute("UPDATE bidder_assignments SET end_date='2026-11-10' WHERE bidder_id=1")
    conn.commit()
    assert owner(conn, "Acme") == 2
    # A checked link says more than the assignment.
    applied(conn, 1, "Acme", day="2026-11-09")
    assert owner(conn, "Acme") == 1


def test_the_organizers_domain_names_the_employer(conn):
    applied(conn, 1, "Acme Robotics")
    applied(conn, 2, "Globex")
    event = interview(conn, "Meeting with Jane", role=None)
    assert owners(conn)[event] is None
    interview_credit._remembered.clear()
    conn.execute("UPDATE interview_events SET organizer_email='jane@careers.acme-robotics.com' WHERE id=?", (event,))
    conn.commit()
    assert owners(conn)[event] == 1


def test_a_company_only_mentioned_in_the_text_is_not_paid_for_another_companys_interview(conn):
    applied(conn, 1, "Remote")
    applied(conn, 2, "Hooli")
    event = interview(conn, "Umbrella", subject="Umbrella remote interview")
    source = conn.execute("SELECT id FROM interview_sources WHERE event_id=?", (event,)).fetchone()[0]
    conn.execute("INSERT INTO interview_source_details VALUES(?,'Our customers include Hooli. Remote interview.')", (source,))
    conn.commit()
    assert owners(conn)[event] is None
    assert owner(conn, "Remote") == 1  # as the employer it still counts


def test_job_numbers_count_only_within_the_company(conn):
    applied(conn, 1, "Acme")
    applied(conn, 2, "Acme")
    applied(conn, 2, "Globex")
    confirmed(conn, 1, "1-Acme-Backend Engineer-2026-11-20", "a", "2026-11-20T18:00:00+00:00", "Acme", refs='["r-12345"]')
    confirmed(conn, 2, "2-Acme-Backend Engineer-2026-11-20", "b", "2026-11-20T18:00:00+00:00", "Acme", refs='["r-99999"]')
    confirmed(conn, 2, "2-Globex-Backend Engineer-2026-11-20", "c", "2026-11-20T18:00:00+00:00", "Globex", refs='["r-12345"]')
    assert owner(conn, "Acme", subject="Interview for R-12345") == 1


def test_a_later_round_follows_the_round_whose_bidder_is_known(conn):
    applied(conn, 1, "Acme", link="https://jobs.example.test/42")
    applied(conn, 2, "Acme")
    first = interview(conn, "Acme", "2026-11-25T16:00:00+00:00", subject="https://jobs.example.test/42")
    second = interview(conn, "Acme", role="Final round")
    other_job = interview(conn, "Acme", "2027-06-01T16:00:00+00:00")
    # The first round is outside the week that is asked for.
    assert week(conn) == [(1, "2026-12-01", "another round")]
    found = owners(conn)
    assert (found[first], found[second], found[other_job]) == (1, 1, None)


def test_an_interview_before_the_application_does_not_follow_a_later_round(conn):
    applied(conn, 1, "Acme", day="2026-12-05")
    before, after = interview(conn, "Acme"), interview(conn, "Acme", "2026-12-08T16:00:00+00:00")
    found = owners(conn)
    assert (found[before], found[after]) == (None, 1)


def test_a_confirmed_application_survives_its_deleted_or_unchecked_row(conn):
    applied(conn, 1, "Acme")
    confirmed(conn, 1, "1-Acme-Backend Engineer-2026-11-20", "a", "2026-11-20T18:00:00+00:00", "Acme", "Backend Engineer")
    conn.execute("DELETE FROM native_rows")
    assert owner(conn, "Acme") == 1
    applied(conn, 1, "Globex")
    confirmed(conn, 1, "1-Globex-Backend Engineer-2026-11-20", "b", "2026-11-20T18:00:00+00:00", "Globex", "Backend Engineer")
    conn.execute("UPDATE native_cells SET value='false' WHERE column_id='1-check'")
    assert owner(conn, "Globex") is None  # taken back from this bidder; two had the profile
    conn.execute("UPDATE bidder_assignments SET end_date='2026-11-10' WHERE bidder_id=1")
    assert owner(conn, "Globex") == 2


def test_an_interviewers_name_is_not_a_company(conn):
    applied(conn, 1, "Morgan")
    event = interview(conn, "Umbrella", role=None, subject="Interview with Morgan Lee")
    conn.execute("UPDATE interview_events SET organizer_name='Morgan Lee' WHERE id=?", (event,))
    assert owners(conn)[event] is None
    assert owner(conn, "Morgan") == 1


def test_an_invitation_for_another_job_does_not_decide(conn):
    applied(conn, 1, "Acme")
    applied(conn, 2, "Acme", role="Data Scientist")
    confirmed(conn, 2, "2-Acme-Data Scientist-2026-11-20", "b", "2026-11-20T18:00:00+00:00", "Acme", "Data Scientist", '["r-99999"]')
    ack(conn, "invite", "2026-11-28T15:00:00+00:00", "Acme", "Data Scientist", '["r-99999"]', category="interview_invite")
    assert owner(conn, "Acme") == 1


def test_the_index_finds_everything_a_full_comparison_finds(conn):
    from mailcheck import interview_job_matches as matching, pipeline_engine as pipeline
    names = ["Acme", "Acme Robotics", "Acme Robotica", "The Acme Robotics Group", "Umbrella", "", "Unknown", "Zed", "AcmeRobotics Inc"]
    for name in names:
        applied(conn, 1, name)
    index = interview_credit._Index(interview_credit._applications(conn, 1))
    known = set(index.by_name)
    for company in ("acme", "acme robotics", "acme robotcs", "zed", "acme robotics group"):
        assert index.related(company) == {n for n in known if pipeline._prefixed(n, company) or pipeline._prefixed(company, n)}
        assert index.exact(company) == {n for n in known if n.replace(" ", "") == company.replace(" ", "")}
        assert index.misspelled(company) == {n for n in known if min(len(n), len(company)) >= 5
                                             and matching.SequenceMatcher(None, company, n).ratio() >= .88}


def test_weeks_use_chicago_days_without_cancelled_interviews(conn):
    applied(conn, 1, "Acme")
    interview(conn, "Acme", "2026-12-07T05:30:00+00:00")  # 23:30 Sunday in Chicago
    interview(conn, "Acme", "2026-12-07T06:30:00+00:00")
    interview(conn, "Acme", "2026-12-02T16:00:00+00:00", status="Cancelled")
    assert [entry[:2] for entry in week(conn)] == [(1, "2026-12-06")]
    assert [entry[:2] for entry in week(conn, WEEK + timedelta(days=7))] == [(1, "2026-12-07")]


def save_rate(conn, bidder, **values):
    payments.save_rate(conn, bidder, payments.RateBody(pay_per_bid="0.05", adjustment_percent="20", **values))
    conn.commit()


def row(conn, bidder=1, monday=WEEK):
    return next(b for b in payments.report(conn, monday, admin=True)["bidders"] if b["id"] == bidder)


def test_interviews_are_paid_only_once_a_rate_is_set_and_are_part_of_the_total(conn):
    for index in range(10):
        applied(conn, 1, f"Company {index}", day="2026-12-01")
        # Pay counts links with a matched confirmation email.
        conn.execute("""INSERT INTO sourcing_check_activity(row_id,bidder_id,account_id,detected_at,source,confirmed_at,message_id)
            VALUES(?,1,1,'2026-12-01T17:00:00+00:00','test','2026-12-01T17:00:00+00:00',?)
            ON CONFLICT(row_id) DO UPDATE SET confirmed_at=excluded.confirmed_at,message_id=excluded.message_id""", (f"1-Company {index}-Backend Engineer-2026-12-01", index + 1))
    applied(conn, 1, "Acme")
    interview(conn, "Acme"), interview(conn, "Acme", "2026-12-03T16:00:00+00:00")
    before = row(conn)
    assert before["interview_daily"] == [0, 1, 0, 1, 0, 0, 0] and before["interview_total"] == 2
    assert (before["interview_amount_cents"], before["gross_amount_cents"]) == (0, 60)
    save_rate(conn, 1, pay_per_interview="0.50")
    after = row(conn)
    # 10 links x $0.05 + 20% = $0.60; the adjustment does not touch the 2 x $0.50 interviews.
    assert after["interview_amount_cents"] == 100
    assert after["gross_amount_cents"] == after["calculated_amount_cents"] == after["payable_amount_cents"] == 160
    # An older page that does not know the option keeps it; blank or zero turns it off.
    save_rate(conn, 1)
    assert row(conn)["pay_per_interview"] == "0.50"
    save_rate(conn, 1, pay_per_interview=None)
    assert row(conn)["gross_amount_cents"] == 60 and row(conn)["pay_per_interview"] is None


def test_deductions_come_off_the_total_including_interviews(conn):
    applied(conn, 1, "Acme")
    interview(conn, "Acme")
    save_rate(conn, 1, pay_per_interview="5")
    payments.save_deduction_rule(conn, payments.DeductionRuleBody(minimum_daily=1, deduction_amount="0.50"))
    paid = row(conn)
    assert (paid["gross_amount_cents"], paid["deduction_total_cents"], paid["calculated_amount_cents"]) == (500, 250, 250)


def test_recorded_payment_keeps_its_amount_and_interview_count(conn):
    applied(conn, 1, "Acme")
    interview(conn, "Acme")
    save_rate(conn, 1, pay_per_interview="0.50")
    body = dict(week=WEEK, expected_count=0, expected_calculated_amount_cents=50, amount="0.50")
    payments.record_payment(conn, 1, payments.PayBody(**body))
    # The interview is cancelled after the payment was recorded.
    conn.execute("UPDATE interview_events SET status='Cancelled'")
    conn.commit()
    changed = row(conn)
    assert (changed["payment"]["interview_count"], changed["payable_amount_cents"]) == (1, 50)
    assert changed["interview_total"] == 0
    with pytest.raises(ValueError, match="Calculated amount changed"):
        payments.edit_payment(conn, 1, payments.EditPayBody(**body, expected_revision=0))
    payments.edit_payment(conn, 1, payments.EditPayBody(**{**body, "expected_calculated_amount_cents": 0, "amount": "0"}, expected_revision=0))
    assert row(conn)["payment"]["interview_count"] == 0


def test_dashboard_current_roster_and_past_credit(conn):
    applied(conn, 1, "Acme")
    interview(conn, "Acme")
    conn.execute("UPDATE bidder_assignments SET end_date='2026-12-08' WHERE bidder_id=1")
    conn.execute("UPDATE bidder_assignments SET end_date='2026-12-09' WHERE bidder_id=2")
    conn.execute("UPDATE bidders SET name='New name' WHERE id=2")
    conn.commit()
    now = datetime(2026, 12, 9, 18, tzinfo=timezone.utc)

    def parts():
        series = dashboard_metrics.report(conn, weeks=4, now=now)["profiles"]["series"]
        return next(p for p in series if p["id"] == 1)["interview_bidders"]

    current, past = parts()
    assert (current["name"], current["past"]) == ("New name", False)
    assert (past["name"], past["past"]) == ("Alex", True)
    for grain in ("points", "daily"):
        assert sum(filter(None, current[grain])) == 0
        assert sum(filter(None, past[grain])) == 1
    conn.execute("UPDATE bidders SET disabled_at='2026-12-09' WHERE id=2")
    conn.commit()
    assert [p["id"] for p in parts()] == [1]


def test_dashboard_splits_a_profile_by_bidder_and_adds_up(conn):
    applied(conn, 1, "Acme")
    applied(conn, 2, "Globex")
    shared = interview(conn, "Acme", accounts=(1, 2))
    interview(conn, "Globex", "2026-12-08T16:00:00+00:00"), interview(conn, "Umbrella", "2026-12-08T17:00:00+00:00")
    now = datetime(2026, 12, 9, 18, tzinfo=timezone.utc)
    profiles = dashboard_metrics.report(conn, weeks=4, now=now)["profiles"]
    profile = next(p for p in profiles["series"] if p["id"] == 1)
    parts = profile["interview_bidders"]
    assert [(p["id"], p["name"]) for p in parts] == [(1, "Alex"), (2, "Blair"), (None, "")]
    assert [p["points"][-2:] for p in parts] == [[1, 0], [0, 1], [0, 1]]
    for grain, own in (("points", profile["points"]), ("daily", profile["daily"])):
        assert [None if all(v is None for v in values) else sum(values) for values in zip(*[p[grain] for p in parts])] == own["interviews"]
    # The shared interview shows its bidder on the other profile too.
    assert next(p for p in profiles["series"] if p["id"] == 2)["interview_bidders"][0]["name"] == "Alex"
    assert shared
    assert "interview_bidders" not in dashboard_metrics.report(conn, weeks=4, now=now, admin=False)["profiles"]["series"][0]


def test_what_a_bidder_may_see(conn):
    applied(conn, 1, "Acme")
    interview(conn, "Acme"), interview(conn, "Umbrella")
    save_rate(conn, 1, pay_per_interview="0.50")
    report = TestClient(create_app()).get(f"/api/payments?week={WEEK}&refresh=false").json()
    assert (report["unmatched_interviews"], report["unmatched_reasons"]) == (1, {"no application found": 1})
    assert [b["interview_total"] for b in report["bidders"]] == [1, 0]
    policy = {"payment_visible": False, "other_work_visible": True}
    seen = payments.bidder_report(payments.report(conn, WEEK, read_only=True), 1, policy)
    assert "unmatched_interviews" not in seen and "unmatched_reasons" not in seen
    assert [b["interview_total"] for b in seen["bidders"]] == [1, 0]
    assert all("interview_amount_cents" not in b and "pay_per_interview" not in b for b in seen["bidders"])
    shown = payments.bidder_report(payments.report(conn, WEEK, read_only=True), 1, {**policy, "payment_visible": True})
    own, other = shown["bidders"]
    assert own["pay_per_interview"] == "0.50" and "pay_per_interview" not in other and "interview_amount_cents" not in other
