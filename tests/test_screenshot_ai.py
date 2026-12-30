import json

import httpx
import pytest

from mailcheck import screenshot_ai as ai

RESULT = {"result": "submitted"}


@pytest.mark.parametrize("response", [
    {"result":"uncertain"}, {"result":"submitted","blocked":True},
    {"result":"not submitted"}, {}, None, "submitted", {"result":True},
])
def test_no_approval_for_ambiguous_or_conflicting_result(response):
    assert ai.verdict(response) == "uncertain"


def test_stage_only():
    assert ai.verdict(RESULT) == "approved"
    assert ai.verdict({"result":"unfinished"}) == "unfinished"


def test_model_protocol(monkeypatch):
    def handle(request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "vision"
        assert body["messages"][1]["content"][1]["image_url"]["url"] == "data:image/png;base64,YWJj"
        assert "Acme" not in str(body)
        return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(RESULT)},"finish_reason":"stop"}]})
    real = ai.LLMClient
    monkeypatch.setattr(ai,"LLMClient",lambda **kw: real(**kw,transport=httpx.MockTransport(handle)))
    assert ai.inspect(("http://localhost:11434","vision"), b"abc") == RESULT


@pytest.mark.parametrize("text,stage", [
    ("Application Submitted!", "submitted"),
    ("Review\nMy Information\nLegal Name\nSam Lee\nPreferred Name\nSam\nSubmit", "prepared"),
    ("First Name\nSam\nLast Name\nLee\nPhone\n5551234567\nEmail Address\nx@example.org\nAddress\nDallas TX 75201\n75201\nResume", "prepared"),
    ("Review\nSubmit\nSecurity code", "unfinished"),
    ("Validation error\nApplication Submitted!", "unfinished"),
])
def test_local_ocr_stages(monkeypatch, text, stage):
    monkeypatch.setattr(ai, "read_text", lambda _: text)
    assert ai.inspect(("http://localhost:11434","gpt-oss-20b"), b"abc") == {"result":stage}


def test_blank_application():
    assert ai.text_stage("First Name\nLast Name\nPhone\nAddress\nResume\nSubmit") is None


def test_ocr_initialization_error(monkeypatch):
    def missing():
        raise ImportError("runtime missing")
    monkeypatch.setattr(ai, "_reader", missing)
    with pytest.raises(ai.OCRFailure) as error:
        ai.read_text(b"image")
    assert ai.failure_code(error.value) == "dependency"


def test_failed_first_image_does_not_block_second(monkeypatch, caplog):
    import sqlite3
    from contextlib import nullcontext
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE browser_evidence(id TEXT PRIMARY KEY, image TEXT, digest TEXT);
        INSERT INTO browser_evidence VALUES ('a','first','x'),('b','second','y');
    """)
    monkeypatch.setattr(ai.db, "session", lambda: nullcontext(conn))
    monkeypatch.setattr(ai, "target", lambda: ("server", "vision"))
    monkeypatch.setattr(ai.evidence, "_WAITING", """
        WITH waiting AS (SELECT id, 1 AS tab_id, id AS row_id, 1 AS received_at
                         FROM browser_evidence WHERE ? IS NOT NULL)
    """)
    def review(_, image):
        if image == "first":
            raise TimeoutError("private-payload")
        return {"result": "submitted"}
    accepted = []
    monkeypatch.setattr(ai, "inspect", review)
    monkeypatch.setattr(ai, "approve", lambda c, job, user: accepted.append(job["id"]))
    ai.configure(conn, True, "admin")
    conn.execute("UPDATE screenshot_ai_settings SET retry_after=9999999999")
    ai.drain()
    assert accepted == ["b"]
    assert "reason=timeout" in caplog.text and "private-payload" not in caplog.text
    for delay in ai.RETRY_DELAYS:
        assert not ai.process_one()
        conn.execute("UPDATE screenshot_ai_reviews SET updated=updated-? WHERE evidence_id='a'", (delay+1,))
        assert ai.process_one()
    conn.execute("UPDATE screenshot_ai_reviews SET updated=0")
    assert not ai.process_one()
    assert ai.retry(conn, "a")
    assert not ai.retry(conn, "a")
    assert ai.process_one()
    assert accepted == ["b"]
    conn.close()
