from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from mailcheck import db
from mailcheck.web import pilot


def test_five_concurrent_applications(tmp_path, monkeypatch):
    monkeypatch.setattr(db.config, "db_path", lambda: tmp_path / "pilot.db")
    app = FastAPI()
    pilot.install(app)
    client = TestClient(app, headers={"x-offerpath-operator":"admin:7"})
    url = "/api/pilot/waits"
    with db.session() as c:
        for i in range(1, 5):
            email = f"applicant{i}@example.org"
            c.execute("INSERT INTO accounts(id,label,email,created_at) VALUES(?,?,?,?)",(i,str(i),email,"v1"))
            c.execute("INSERT INTO pilot_profiles VALUES(?,?,?,?,?,?)",(i,"v1",email,"rev","{}",b"pdf"))
    jobs = [dict(account=aid, employer="Example Inc", title="AI Agent Engineer",
                 provider="greenhouse", posting=str(100+i), revision="rev", attempt=str(uuid4()))
            for i, aid in enumerate([1,2,3,4,1])]

    def register(job):
        return client.post(url,json=job).status_code
    with ThreadPoolExecutor(max_workers=5) as pool:
        assert list(pool.map(register, jobs)) == [200]*5
    assert register(jobs[0]) == 200
    assert register(dict(jobs[0],account=2)) == 422

    def send(job, text, sender="alerts@greenhouse.io", age="now"):
        with db.session() as c:
            return c.execute("""INSERT INTO messages(account_id,message_id,from_addr,subject,body_text,date_utc,fetched_at)
                VALUES(?,?,?,'Example Inc job application verification code',?,datetime(?),datetime('now'))""",
                (job["account"],str(uuid4()),sender,text,age)).lastrowid

    send(jobs[0],"AI Agent Engineer","alerts@fakegreenhouse.io")
    send(jobs[0],"AI Agent Engineer password reset")
    send(jobs[0],"AI Agent Engineer",age="2020-01-01")
    send(jobs[0],"AI Agent Engineer https://job-boards.greenhouse.io/example/jobs/999")
    send(jobs[2],"Senior AI Agent Engineer")
    send(jobs[2],"AI Agent Engineer II")
    send(jobs[2],"https://unrelated.example/jobs/102")
    send(jobs[2],"AI Agent Engineer https://boards.greenhouse.io/embed/job_app?for=example&token=999")
    assert not any(r["ready"] for r in client.get(url).json())
    ids = {}
    for j in reversed(jobs):
        ids[j["attempt"]] = send(j,"AI Agent Engineer https://job-boards.greenhouse.io/example/jobs/"+j["posting"])
    rows = client.get(url).json()
    assert len(rows)==5
    assert {r["attempt"]:r["messageId"] for r in rows} == ids
    for r in rows:
        link = f"{url}/{r['attempt']}/message/{r['messageId']}"
        assert client.get(link).status_code == 200
        assert client.get(link+"0").status_code == 404
        assert client.get(link,headers={"x-offerpath-operator":"admin:8"}).status_code == 404
    # A duplicate email must revoke the previous link, even if it was already displayed.
    send(jobs[1],"AI Agent Engineer https://job-boards.greenhouse.io/example/jobs/101")
    key = jobs[1]["attempt"]
    assert client.get(f"{url}/{key}/message/{ids[key]}").status_code == 404
    send(jobs[0],"AI Agent Engineer")
    assert sum(r["ready"] for r in client.get(url).json())==2
    with db.session() as c:
        c.execute("UPDATE pilot_profiles SET revision='changed' WHERE account_id=3")
    assert not any(r["account"]==3 for r in client.get(url).json())
    assert client.get(url,headers={"x-offerpath-operator":"admin:8"}).json()==[]
    with db.session() as c:
        c.execute("UPDATE pilot_waits SET started=started-601")
    assert client.get(url).json()==[]
