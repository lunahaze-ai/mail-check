from mailcheck import application_quality as quality


def rating(*pairs):
    rows = quality.clean([dict(question=q,value=v,kind="written" if q.startswith("Why") else "contact")
                          for q,v in pairs])
    return quality.evaluate(rows, dict(first="Alex",email="alex@example.org",phone="+1 212 555 0101"))


def test_coverage_and_contact_checks():
    full = [("First name","Alex"),("Email","Alex@Example.org"),("Phone","(212) 555-0101")]
    assert rating(*full)["level"] == "High"
    assert rating(*full, ("Website",""))["level"] == "Mid"
    assert rating(*full, ("Why this job?","N/A"))["level"] == "Low"
    assert rating(*full, ("Why this job?","I have done this work before."))["level"] == "Mid"
    assert rating(*full[:2])["level"] == "Unrated"
    assert rating(*full[:2], ("Phone","555-555-1234"))["level"] == "Low"


def test_private_and_unknown_fields():
    report = rating(("Password","secret"),("Verification code","123456"),("Gender","private"),
                    ("Bank account","secret"),("Other question","private"))
    assert report["total"] == 1
    assert report["fields"][0]["value"] == "Filled"
    assert "private" not in str(report)
    assert quality.clean([None,{},{"question":"Invalid","value":[]}]) == []


def test_optional_model_only_sees_writing(monkeypatch):
    import json
    import sqlite3
    from contextlib import nullcontext

    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE application_quality(evidence_id TEXT, created REAL, report TEXT)")
    data = rating(("First name","Alex"), ("Email","alex@example.org"), ("Why here?", "I enjoy building databases."))
    conn.execute("INSERT INTO application_quality VALUES('test',?,?)", (quality.time.time(), json.dumps(data)))
    monkeypatch.setattr(quality.db,"session",lambda: nullcontext(conn))
    endpoint = ("http://localhost:11434", "local")
    monkeypatch.setattr(quality.screenshot_ai,"target",lambda:endpoint)
    monkeypatch.setattr(quality.screenshot_ai,"setting",lambda c:dict(target=quality.screenshot_ai.identity(endpoint),generation="one"))
    calls = []

    class Model:
        def complete(self, prompt, message, **kwargs):
            calls.append(json.loads(message))
            return '{"ratings":["Specific"]}'

    monkeypatch.setattr(quality,"LLMClient",lambda **kw:nullcontext(Model()))
    quality.assess("test")
    assert calls == [[["Why here?", "I enjoy building databases."]]]
    assert quality.load(conn,"test")["level"] == "High"
    conn.close()
