"""Revocable Pilot grants, isolated from interactive sessions."""
import hashlib
import re
import secrets
import time
from fastapi import HTTPException, Request, Response
from ..control_store import RevokedSession

ROUTES = {"GET": r"/api/pilot/(directory|profiles/[0-9]+|waits)",
          "POST": r"/api/pilot/(sheets/[0-9]+|waits)"}


def authenticate(store, auth, method, path):
    if not re.fullmatch(ROUTES.get(method, r"(?!)"),path):
        return None
    match = re.fullmatch(r"Bearer pilot_([a-f0-9]{64})",auth)
    if not match:
        return None
    digest = hashlib.sha256(match[1].encode()).hexdigest()
    with store.connect() as c:
        row = c.execute("SELECT *,workspace_id AS selected_workspace FROM pilot_devices WHERE digest=?", (digest,)).fetchone()
        identity = store._identity(c,row) if row else None
        if not identity or identity["must_change_password"]:
            return None
        if row["pending_until"] is not None:
            # First directory read proves that the Windows companion holds the secret.
            if path!="/api/pilot/directory" or row["pending_until"]<=time.time():
                return None
        return identity


def activate(store, auth, workspace):
    digest=hashlib.sha256(auth.removeprefix("Bearer pilot_").encode()).hexdigest()
    with store.connect() as c:
        if c.execute("SELECT 1 FROM pilot_devices WHERE digest=? AND pending_until IS NOT NULL",(digest,)).fetchone():
            c.execute("UPDATE pilot_devices SET pending_until=NULL WHERE digest=? AND workspace_id=? AND pending_until>?",
                      (digest,workspace,time.time()))


def recheck(store,auth,method,path,identity):
    if authenticate(store,auth,method,path)!=identity:
        raise RevokedSession("Pilot device disconnected.")


def install(app,store,cookie):
    @app.api_route("/api/pilot/devices",methods=["GET","POST"])
    def manage(request:Request,response:Response,body:dict|None=None):
        response.headers["Cache-Control"]="private, no-store"
        workspace=request.headers.get("x-offerpath-workspace")
        with store.connect() as c:
            c.execute("BEGIN IMMEDIATE" if body is not None else "BEGIN")
            who=store.require_session(c,request.cookies.get(cookie),workspace=workspace)
            if who["must_change_password"] or who["role"]!="admin":
                raise HTTPException(403)
            uid=who["user_id"]
            if request.method=="POST":
                if not isinstance(body,dict) or request.headers.get("origin")!=f'{request.url.scheme}://{request.headers.get("host")}':
                    raise HTTPException(403,"Invalid pairing origin.")
                if body.get("action")=="pair":
                    digest=body.get("digest")
                    name=body.get("name")
                    if not isinstance(digest,str) or not re.fullmatch("[a-f0-9]{64}",digest) or not isinstance(name,str) or not 1<=len(name)<=64 or not name.isprintable():
                        raise HTTPException(422)
                    c.execute("DELETE FROM pilot_devices WHERE pending_until<=?",(time.time(),))
                    ident=secrets.token_hex(12)
                    now=int(time.time())
                    version=c.execute("SELECT version FROM users WHERE id=?",(uid,)).fetchone()[0]
                    changed=c.execute("""INSERT OR IGNORE INTO pilot_devices
                        (id,digest,user_id,workspace_id,version,owner_version,name,created,expires,pending_until)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",(ident,digest,uid,workspace,version,
                        store._owner_version() if who["is_owner"] else None,name,now,now+365*86400,now+120 if body.get("confirm") is True else None))
                    if not changed.rowcount:
                        raise HTTPException(409)
                    store.audit(c,uid,"pilot.device.pair",ident)
                    return dict(id=ident,workspace=workspace,user=uid)
                if body.get("action")!="revoke" or not isinstance(body.get("id"),str):
                    raise HTTPException(422)
                changed=c.execute("DELETE FROM pilot_devices WHERE id=? AND workspace_id=? AND user_id=?",
                                  (body["id"],workspace,uid))
                if not changed.rowcount:
                    raise HTTPException(404)
                store.audit(c,uid,"pilot.device.revoke",body["id"])
            return [dict(r) for r in c.execute("""SELECT id,name,created,expires FROM pilot_devices
                WHERE user_id=? AND workspace_id=? AND expires>? AND pending_until IS NULL ORDER BY created DESC""",(uid,workspace,time.time()))]
