from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mailcheck import db, native_sourcing as sheets
from mailcheck.web import pilot


def test_distribution(tmp_path, monkeypatch):
    monkeypatch.setattr(db.config,"db_path",lambda:tmp_path/"sheets.db")
    app=FastAPI()
    pilot.install(app)
    client=TestClient(app)
    url="/api/pilot/sheets/1"
    assert client.post(url,json={"action":"list"}).status_code==403
    client.headers["x-offerpath-operator"]="admin:7"
    def post(action,**args):
        return client.post(url,json=dict(action=action,email="a@example.org",revision="v",**args))
    with db.session() as c:
        c.execute("INSERT INTO accounts(id,label,email,created_at) VALUES(1,'A','a@example.org','one')")
        c.execute("INSERT INTO pilot_profiles VALUES(1,'one','a@example.org','v','{}',?)",(b'pdf',))
        for i in range(1,5):
            c.execute("INSERT INTO bidders(id,name,created_at) VALUES(?,?,'2020-01-01')",(i,"Bidder"+str(i)))
            c.execute("INSERT INTO bidder_assignments(bidder_id,account_id,account_label,start_date) VALUES(?,1,'A',?)",
                      (i,'2020-01-01' if i<4 else '2099-01-01'))
        c.execute("INSERT INTO sourcing_blocked_companies VALUES('blocked','Blocked')")
        c.commit()
        for i in range(1,5):
            sheets.create_tab(c,sheets.create_book(c,i),1,"A")
    initial=post("list").json()
    assert len(initial["tabs"])==3
    config={"enabled":True,"one-page":[1,2,3],"complex":[2,3]}
    assert post("save",settings=dict(config,complex=[4]),version="").status_code==409
    saved=post("save",settings=config,version="").json()
    assert post("save",settings=config,version="").status_code==409
    def job(i,category="one-page"):
        return dict(operation=uuid4().hex,version=saved["version"],source="jobright",category=category,
                    url=f"https://job-boards.greenhouse.io/example/jobs/{i}",company="Example",title="Engineer",
                    collected=datetime.now(timezone.utc).isoformat())
    jobs=[job(i) for i in range(12)]+[job(i,"complex") for i in range(20,24)]+[job(2),dict(job(30),company="Blocked")]
    def send(batch):
        response=post("deliver",jobs=batch)
        assert response.is_success,response.text
        return response.json()
    with ThreadPoolExecutor(max_workers=5) as pool:
        batches=[jobs[i::5] for i in range(5)]
        results=list(pool.map(send,batches))
    assert results[0]==send(batches[0])
    stats=post("list").json()["stats"]
    assert sorted(r["total"] for r in stats if r["status"]=="distributed")==[2,2,4,4,4]
    assert {r["status"] for r in stats}=={"distributed","duplicates","blocked_companies"}
    args=dict(day=initial["today"],category="one-page",tabs=[1,2,3])
    preview=post("preview",**args).json()
    assert len(preview["jobs"])==12,preview
    chosen={j["id"]:j["token"] for j in preview["jobs"]}
    op=str(uuid4())
    for _ in range(2):
        assert post("reserve",**args,operation=op,selected=chosen).is_success
    assert post("reserve",**args,operation=str(uuid4()),selected=chosen).status_code==409
    assert post("preview",**args).json()["counts"]["imported"]==12
    # A single capture feeds two independent applicant inboxes, even with reciprocal settings.
    with db.session() as c:
        c.execute("INSERT INTO accounts(id,label,email,created_at) VALUES(2,'B','b@example.org','two')")
        c.execute("INSERT INTO pilot_profiles VALUES(2,'two','b@example.org','v','{}',?)",(b'pdf',))
        c.execute("INSERT INTO bidder_assignments(bidder_id,account_id,account_label,start_date) VALUES(1,2,'B','2020-01-01')")
        c.commit()
        sheets.create_tab(c,sheets.create_book(c,1),2,"B")
    def second(action,**kw):
        response=client.post("/api/pilot/sheets/2",json=dict(action=action,email="b@example.org",revision="v",**kw))
        assert response.is_success,response.text
        return response.json()
    target=second("list")
    tid=target["tabs"][0]["id"]
    dest={"enabled":True,"one-page":[tid],"complex":[],"also":[target["recipients"][0]["key"]]}
    second("save",version="",settings=dest)
    other=post("list").json()["recipients"][0]
    assert other["categories"]==["one-page"]
    saved=post("save",version=saved["version"],settings=dict(config,also=[other["key"]])).json()
    batch=[job(2),job(70),job(71,"complex")]
    assert send(batch)==send(batch)
    other_args=dict(args,tabs=[tid])
    links=second("preview",**other_args)["jobs"]
    assert len(links)==2 and {j["url"] for j in links}=={j["url"] for j in batch[:2]}
    assert len(post("preview",**args).json()["jobs"])==1
    with db.session() as c:
        c.execute("UPDATE accounts SET enabled=0 WHERE id=2")
    held=job(72)
    assert send([held])["results"][held["operation"]]["status"]=="paused"
    saved=post("save",version=saved["version"],settings=dict(config,also=[])).json()
    with db.session() as c:
        c.execute("UPDATE native_tabs SET archived=1 WHERE id=1")
    assert post("preview",**args).status_code==409
    with db.session() as c:
        c.execute("UPDATE bidders SET disabled_at='2026-01-01' WHERE id=2")
    assert not any(t["bidderId"]==2 for t in post("list").json()["tabs"])
    pending=job(91)
    assert send([pending])["results"][pending["operation"]]["status"]=="paused"
