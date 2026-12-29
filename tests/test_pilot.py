import base64
import httpx
from tests.test_workspace_gateway import system, login
import uuid
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mailcheck import db
from mailcheck.web import pilot


def test_admin_sync(tmp_path, monkeypatch):
    path = tmp_path / "pilot.sqlite"
    monkeypatch.setattr(db.config, "db_path", lambda: path)
    with db.session() as c:
        c.execute("INSERT INTO accounts(id,label,email,created_at) VALUES(1,'Example','test@example.org','v1')")
    app = FastAPI()
    pilot.install(app)
    client = TestClient(app)
    url = "/api/pilot/profiles"
    assert client.get(url).status_code == 403
    client.headers["x-offerpath-operator"] = "admin:1"
    assert client.get(url, headers={"x-offerpath-viewer":"bidder"}).status_code == 403
    body = dict(email="test@example.org", revision="", fields=dict(name="Test Person", same=True,
                address="1 Main, Houston, TX 77036"), overrides={}, pdf=base64.b64encode(b"%PDF-test%%EOF").decode())
    for invalid in ({"home":"bad"}, {"linkedin":"github.com/test"}, {"name":"../Test Person"}, {"phone":"abc"}):
        assert client.post(url+"/1",json={**body,"fields":{**body["fields"],"same":False,**invalid}}).status_code == 422
    assert client.post(url+"/1",json={**body,"pdf":"bad"}).status_code == 422
    assert client.post(url+"/1", json=body).is_success
    entry = client.get("/api/pilot/directory").json()["accounts"][0]
    assert entry["generation"] == "v1" and entry["fields"] == {"name":"Test Person"}
    assert "pdf" not in entry and "overrides" not in entry
    assert client.post(url+"/1", json=body).status_code == 409
    assert "pdf" not in client.get(url).text
    # Older clients and existing database rows cannot supersede global answers.
    with db.session() as c:
        import json
        legacy = dict(fields=body["fields"], overrides={"unrestricted":"Yes","sponsor":"Yes"})
        c.execute("UPDATE pilot_profiles SET fields=? WHERE account_id=1", (json.dumps(legacy),))
    assert "overrides" not in client.get(url).json()["accounts"][0]
    old = client.get(url+"/1").json()
    assert old["overrides"] == {} and old["defaults"]["version"] != ""
    assert client.post("/api/pilot/defaults",json={"version":"","values":{"authorized":"No","sponsor":"No"}}).is_success
    synced = client.get(url+"/1").json()
    assert synced["defaults"]["values"]["sponsor"] == "No"
    assert synced["defaults"]["version"] != old["defaults"]["version"]
    assert synced["defaults"]["version"] == client.get("/api/pilot/directory").json()["defaults"]["version"]
    assert client.post(url+"/1",json={**body,"revision":synced["revision"],"overrides":{"sponsor":"Yes"}}).is_success
    assert client.get(url+"/1").json()["overrides"] == {}
    rev = client.get(url+"/1").json()["revision"]
    waits = "/api/pilot/waits"
    pending = dict(account=1, revision=rev, employer="Example", title="Engineer", provider="greenhouse", posting="123", attempt=str(uuid.uuid4()))
    assert client.post(waits, json=pending).is_success
    with db.session() as c:
        for i, text in enumerate(["Example job application sign in verification code", "Example job application verification code"]):
            c.execute("""INSERT INTO messages(account_id,message_id,date_utc,fetched_at,subject,from_addr)
                         VALUES(1,?,datetime('now'),datetime('now'),?,'alerts@greenhouse.io')""", (str(i),text+" Engineer"))
    found = client.get(waits).json()[0]
    assert found["ready"]
    link = f"{waits}/{pending['attempt']}/message/{found['messageId']}"
    assert client.get(link).text.endswith("Engineer\n\n")
    assert client.get(link,headers={"x-offerpath-operator":"admin:2"}).status_code == 404
    assert client.post(waits,json={**pending,"attempt":str(uuid.uuid4())}).is_success
    assert not any(row["ready"] for row in client.get(waits).json())
    assert client.get(link).status_code == 404
    assert client.post(waits,json={"attempt":pending["attempt"],"done":True}).is_success
    assert not client.get(waits).json()[0]["ready"]
    with db.session() as c:
        c.execute("UPDATE accounts SET enabled=0")
    assert client.get(url+"/1").status_code == 404
    assert not client.get(waits).json()


def test_pilot_gateway(system, monkeypatch, tmp_path):
    gateway, _, _ = system
    monkeypatch.setattr(db.config, "db_path", lambda: tmp_path / "worker.sqlite")
    worker = FastAPI()
    pilot.install(worker)
    original = httpx.AsyncClient
    with TestClient(gateway) as client:
        path = "/api/pilot/directory"
        assert client.get(path).status_code == 401
        session = login(client)
        assert session["user_id"]
        monkeypatch.setattr("mailcheck.web.gateway.httpx.AsyncClient",
                            lambda **kwargs: original(transport=httpx.ASGITransport(app=worker), **kwargs))
        assert client.get(path,headers={"X-OfferPath-Workspace":"other"}).status_code == 409
        response = client.get(path)
        assert response.status_code == 200, response.text
        assert response.json()["accounts"] == []
        assert "no-store" in response.headers["cache-control"]
        assert client.post("/api/pilot/defaults",json={"version":"","values":{"authorized":"Yes"}}).is_success
        assert client.get(path).json()["defaults"]["version"]
        client.post("/api/auth/logout")
        assert client.get(path).status_code == 401
