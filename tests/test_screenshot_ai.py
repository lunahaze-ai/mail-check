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
