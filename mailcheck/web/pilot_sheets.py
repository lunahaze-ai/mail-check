"""Admin-only distribution to existing bidder tabs. No bidder login or payment writes."""
from collections import Counter, defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo
import hashlib
import json
import re
import time
import uuid
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException

from .. import db, native_sourcing as sheets, sourcing_filters as filters, sourcing_structure
from ..job_links import _one_page_link

CATEGORIES = ("one-page", "complex")
EMPTY = {"enabled": False, "one-page": [], "complex": []}


def require(ok, message="Invalid sheet request.", status=422):
    if not ok:
        raise HTTPException(status, message)


def digest(value):
    if isinstance(value,dict):
        value = {k:v for k,v in value.items() if k!="version"}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def eligible(c, aid):
    day = sheets._chicago_today()
    return {r["id"]: dict(r) for r in c.execute("""
        SELECT t.id,t.title,b.id bidderId,b.name bidder FROM native_tabs t
        JOIN native_books book ON book.id=t.book_id JOIN bidders b ON b.id=book.bidder_id
        WHERE t.archived=0 AND t.account_id=? AND b.removed_at IS NULL AND b.disabled_at IS NULL AND EXISTS (
            SELECT 1 FROM bidder_assignments a WHERE a.account_id=t.account_id AND a.bidder_id=b.id
            AND a.start_date<=? AND (a.end_date IS NULL OR a.end_date>=?))
        ORDER BY b.name,t.id""", (aid,day,day))}


def choices(ids, tabs):
    require(isinstance(ids,list) and len(ids)<=100 and all(type(i) is int for i in ids))
    require(len(set(ids))==len(ids) and set(ids)<=tabs.keys(), "Sheet assignment changed. Refresh destinations.",409)
    return ids


def valid_url(value):
    if not isinstance(value,str) or len(value)>4096 or re.search(r"[\s\\]",value):
        return False
    try:
        u=urlsplit(value)
        host=(u.hostname or "").lower()
        return (u.scheme in ("https","http") and "." in host and not u.username and not u.password
                and not any(host==d or host.endswith("."+d) for d in ("linkedin.com","jobright.ai","hiringcafe.com")))
    except ValueError:
        return False


def field(value, length):
    require(isinstance(value,str) and len(value)<=length)
    return " ".join(value.split())


def deliver(c, aid, actor, settings, tabs, body, version):
    jobs=body.get("jobs")
    require(isinstance(jobs,list) and 0<len(jobs)<=40)
    result={}
    incoming={}
    meta={}
    for job in jobs:
        require(isinstance(job,dict))
        op=field(job.get("operation"),64)
        require(re.fullmatch("[a-f0-9]{32}",op) and op not in result)
        prior=c.execute("SELECT status,tab_id,fingerprint FROM pilot_deliveries WHERE account_id=? AND operation=?",(aid,op)).fetchone()
        if prior:
            require(prior[2]==digest(job),"Operation reused with different data.",409)
            result[op]={"status":prior[0],"tab":prior[1]}
            continue
        cat=job.get("category")
        require(cat in CATEGORIES and job.get("source") in ("jobright","hiringcafe"))
        dest=settings[cat]
        result[op]={"status":"paused"}
        if not settings["enabled"] or not dest or not set(dest)<=tabs.keys() or job.get("version")!=version:
            continue
        try:
            dt=datetime.fromisoformat(job["collected"])
            require(dt.tzinfo and dt.timestamp()<=time.time()+300)
            day=dt.astimezone(ZoneInfo(sheets.QUEUE_ZONE)).date().isoformat()
        except (KeyError,TypeError,ValueError,OverflowError):
            raise HTTPException(422,"Invalid collection time.") from None
        link=job.get("url")
        company=field(job.get("company",""),200)
        role=field(job.get("title",""),300)
        if not valid_url(link) or not company or not role:
            result[op]={"status":"review"}
            continue
        incoming[op]=dict(link=link,company=company,role=role)
        meta[op]=(job,cat,day)
    if not incoming:
        return result
    reasons=filters.filter_rows(c,{"id":-1,"account_id":aid},incoming,preview=incoming)
    counts={}
    groups=defaultdict(list)
    for op in incoming:
        job,cat,day=meta[op]
        if op in reasons:
            result[op]={"status":reasons[op]}
            continue
        if (cat,day) not in counts:
            counts[cat,day]=Counter(dict(c.execute("""SELECT tab_id,count(*) FROM pilot_deliveries
                WHERE account_id=? AND category=? AND work_date=? AND status='distributed' GROUP BY tab_id""",(aid,cat,day))))
        tally=counts[cat,day]
        tid=min(settings[cat],key=lambda t:(tally[t],t))
        tally[tid]+=1
        groups[tid,day].append(op)
    for (tid,day),ops in groups.items():
        tab=c.execute("SELECT * FROM native_tabs WHERE id=?",(tid,)).fetchone()
        kinds=[r[0] for r in c.execute("SELECT kind FROM native_columns WHERE tab_id=? ORDER BY position,id",(tid,))]
        require({"company","role","link","check"}<=set(kinds),"Restore required sheet columns.",409)
        rows=[[incoming[op].get(k,"") for k in kinds] for op in ops]
        ids=[]
        summary=sourcing_structure.append_cells(c,tab,rows,work_date=day,inserted=ids)
        require(len(ids)==len(ops) and not filters.removed_count(summary),"Sheet changed during distribution.",409)
        sheets.record_operation(c,tid,uuid.uuid4().hex,{"pilot":ops},structural=True)
        for op,rid in zip(ops,ids):
            result[op]=dict(status="distributed",tab=tid,row=rid)
    for op,item in incoming.items():
        job,cat,day=meta[op]
        outcome=result[op]
        tid=outcome.get("tab")
        c.execute("INSERT INTO pilot_deliveries VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (aid,op,digest(job),actor,job["source"],cat,day,outcome["status"],tid,
                   tabs[tid]["bidderId"] if tid else None,outcome.get("row"),filters.link_key(item["link"]),int(time.time())))
    return {k:dict(status=v["status"],tab=v.get("tab")) for k,v in result.items()}


def available(c,aid,actor,tabs,body,reserve):
    ids=choices(body.get("tabs"),tabs)
    cat=body.get("category")
    require(ids and cat in CATEGORIES)
    day=body.get("day")
    require(isinstance(day,str) and date.fromisoformat(day).isoformat()==day)
    op=body.get("operation")
    if reserve:
        require(isinstance(op,str) and re.fullmatch("[a-f0-9-]{36}",op))
    marks=",".join("?" for _ in ids)
    rows={}
    for r in c.execute(f"""SELECT r.id,r.tab_id,k.kind,v.value,d.category,d.link_key
        FROM native_rows r JOIN native_cells v ON v.row_id=r.id JOIN native_columns k ON k.id=v.column_id
        LEFT JOIN pilot_deliveries d ON d.row_id=r.id AND d.account_id=?
        WHERE r.tab_id IN ({marks}) AND r.work_date=? AND k.kind IN ('company','role','link','check')
        AND COALESCE(r.link_updated_at,r.created_at,0)>=? ORDER BY r.tab_id,r.position,r.id""",
        (aid,*ids,day,time.time()-sheets.LINK_RETENTION_SECONDS)):
        rows.setdefault(r["id"],dict(tab=r["tab_id"],category=r["category"],original=r["link_key"]))[r["kind"]]=r["value"]
    candidates={}
    counts=Counter()
    for rid,row in rows.items():
        link=row.get("link","")
        if not valid_url(link):
            continue
        key=filters.link_key(link)
        category=row["category"] if row["original"]==key else (
            "one-page" if _one_page_link(link) or urlsplit(link).hostname in ("jobs.lever.co","jobs.eu.lever.co") else "complex")
        if category!=cat:
            continue
        if row.get("check")=="true":
            counts["checked"]+=1
            continue
        prior=c.execute("SELECT operation,actor,row_id FROM pilot_queue_imports WHERE account_id=? AND link_key=?",(aid,key)).fetchone()
        if prior and not (reserve and tuple(prior)==(op,actor,rid)):
            counts["imported"]+=1
            continue
        candidates[rid]=row
    rejected=filters.filter_rows(c,{"id":-1,"account_id":aid},candidates,preview=candidates,exclude=candidates)
    counts["filtered"]=len(rejected)
    jobs=[]
    selected=body.get("selected",{})
    if reserve:
        require(isinstance(selected,dict) and 0<len(selected)<=100)
    for rid,row in candidates.items():
        if rid in rejected:
            continue
        token=digest([rid,row,day,cat])
        if reserve and selected.get(rid)!=token:
            continue
        if reserve:
            c.execute("INSERT OR IGNORE INTO pilot_queue_imports VALUES(?,?,?,?,?,?,?)",
                      (aid,filters.link_key(row["link"]),op,actor,row["tab"],rid,int(time.time())))
        jobs.append(dict(id=rid,token=token,tab=row["tab"],url=row["link"],company=row.get("company","")[:160],
                         title=row.get("role","")[:240]))
    if reserve:
        require(len(jobs)==len(selected),"Sheet or queue changed. Preview again.",409)
    offset=0 if reserve else body.get("offset",0)
    require(type(offset) is int and offset>=0)
    return dict(jobs=jobs[offset:offset+100],total=len(jobs),counts=counts)


def recipients(c, source):
    """Only active, configured profiles in this workspace. Bind to mailbox identity."""
    options = {}
    for aid,email,generation,fields,raw in c.execute("""
        SELECT a.id,a.email,a.created_at,p.fields,d.settings FROM accounts a
        JOIN pilot_profiles p ON p.account_id=a.id AND p.generation=a.created_at AND p.email=a.email
        LEFT JOIN pilot_distribution d ON d.account_id=a.id AND d.generation=a.created_at AND d.email=a.email
        WHERE a.enabled=1 AND a.id<>? AND p.revision IS NOT NULL ORDER BY a.email""",(source,)):
        routes = json.loads(raw) if raw else EMPTY
        tabs = eligible(c,aid)
        categories = [k for k in CATEGORIES if routes["enabled"] and routes[k] and set(routes[k])<=tabs.keys()]
        key = digest([aid,email,generation])
        name = json.loads(fields).get("fields",{}).get("name") or email
        options[key] = (dict(key=key,name=name,email=email,categories=categories),aid,routes,tabs)
    return options


def distribute(c, aid, actor, settings, tabs, body, version, options):
    # One transaction, one hop. A rejected source link can still qualify elsewhere.
    keys = settings.get("also",[])
    if not keys:
        return deliver(c,aid,actor,settings,tabs,body,version)
    jobs = body.get("jobs")
    require(isinstance(jobs,list) and 0<len(jobs)<=40 and all(isinstance(j,dict) for j in jobs))
    stale = any(key not in options or not options[key][0]["categories"] for key in keys)
    if stale:
        return deliver(c,aid,actor,EMPTY,tabs,body,version)
    fresh = [j for j in jobs if isinstance(j.get("operation"),str) and not c.execute(
        "SELECT 1 FROM pilot_deliveries WHERE account_id=? AND operation=?",(aid,j["operation"])).fetchone()]
    result = deliver(c,aid,actor,settings,tabs,body,version)
    for key in keys:
        info,target,routes,destinations = options[key]
        batch = [dict(j,operation=digest([aid,j["operation"],key])[:32]) for j in fresh
                 if j["category"] in info["categories"] and result[j["operation"]]["status"] not in ("paused","review")]
        if batch:
            deliver(c,target,actor,routes,destinations,{"jobs":batch},version)
    return result


def attach(router,admin,account):
    @router.post("/sheets/{aid}")
    def sheets_api(aid:int,body:dict,actor=Depends(admin)):
        action=body.get("action")
        require(action in ("list","save","deliver","preview","reserve"))
        try:
            with db.session() as c, sheets.atomic(c,deferred=action in ("list","preview")):
                email,generation,revision,*_=account(c,aid)
                require(revision and revision==body.get("revision") and email==body.get("email"),
                        "Applicant changed. Sync OfferPath again.",409)
                tabs=eligible(c,aid)
                row=c.execute("SELECT version,settings FROM pilot_distribution WHERE account_id=? AND email=? AND generation=?",
                              (aid,email,generation)).fetchone()
                version,settings=(row[0],json.loads(row[1])) if row else ("",EMPTY)
                options=recipients(c,aid) if action in ("list","save") or settings.get("also") else {}
                if action=="deliver":
                    return {"results":distribute(c,aid,actor,settings,tabs,body,version,options)}
                if action in ("preview","reserve"):
                    return available(c,aid,actor,tabs,body,action=="reserve")
                if action=="save":
                    require(version==body.get("version"),"Settings changed. Reload before saving.",409)
                    values=body.get("settings")
                    require(isinstance(values,dict) and type(values.get("enabled")) is bool)
                    also=values.get("also",settings.get("also",[]))
                    require(isinstance(also,list) and all(isinstance(k,str) and k in options and
                            options[k][0]["categories"] for k in also) and len(set(also))==len(also),
                            "Refresh additional applicants and check their sheets.",409)
                    settings={"also":also,"enabled":values["enabled"],**{k:choices(values.get(k),tabs) for k in CATEGORIES}}
                    require(not settings["enabled"] or any(settings[k] for k in CATEGORIES),"Choose at least one destination.")
                    version=uuid.uuid4().hex
                    c.execute("INSERT OR REPLACE INTO pilot_distribution VALUES(?,?,?,?,?)",
                              (aid,generation,email,version,json.dumps(settings)))
                today=sheets._chicago_today()
                stats=[dict(r) for r in c.execute("""SELECT category,tab_id AS tab,status,count(*) AS total FROM pilot_deliveries
                    WHERE account_id=? AND work_date=? GROUP BY category,tab_id,status""",(aid,today))]
                return dict(version=version,settings=settings,tabs=list(tabs.values()),today=today,stats=stats,
                            recipients=[item[0] for item in options.values()])
        except (ValueError, FileExistsError) as exc:
            raise HTTPException(422,str(exc)) from None
