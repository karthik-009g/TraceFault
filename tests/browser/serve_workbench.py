"""Disposable browser-test API + actual worker. Never used as production server."""
import json,os,secrets,threading,time
from pathlib import Path
from uuid import uuid4
import jwt,uvicorn
from sqlalchemy import text
from redis import Redis
from tracefault.api.app import create_app
from tracefault.api.workbench import Settings
from tracefault.api.static import mount_workbench
from tracefault.api.fixture_profile import handle
from tracefault.auth.jwt_auth import JWTConfig
from tracefault.db.migrate import migrate
from tracefault.db.session import make_engine
from tracefault.db.models import tables as t
from tracefault.execution import jobs
from tracefault.artifacts.store import FileStore

def main():
    url=os.environ["TRACEFAULT_TEST_DATABASE_URL"]
    engine=make_engine(url)
    with engine.connect() as c:
        if c.scalar(text("select current_database()"))!="tracefault_test":raise ValueError("disposable test DB required")
    migrate(url,"0008")
    redis=Redis.from_url(os.environ["TRACEFAULT_TEST_REDIS_URL"],socket_timeout=2)
    wakeups=jobs.RedisWakeups(redis,key="browser:"+uuid4().hex)
    store=FileStore(os.environ["TRACEFAULT_BROWSER_STORE"])
    config=JWTConfig(secrets.token_bytes(32),"tracefault-browser-test","tracefault-browser-api")
    project,other,tenant,other_tenant=uuid4(),uuid4(),uuid4(),uuid4()
    users={r:uuid4() for r in ("OPERATOR","REVIEWER","VIEWER","FOREIGN")}
    with engine.begin() as c:
        jobs.configure_pool(c,"reference",2)
        for pid,tid,name in ((project,tenant,"Evidence laboratory"),(other,other_tenant,"Foreign laboratory")):
            c.execute(t["tenants"].insert().values(id=tid,name=str(tid)))
            c.execute(t["projects"].insert().values(id=pid,name=name,slug=str(pid)))
            c.execute(t["project_tenants"].insert().values(project_id=pid,tenant_id=tid))
        for role,uid in users.items():
            tid=other_tenant if role=="FOREIGN" else tenant
            c.execute(t["users"].insert().values(id=uid,subject=str(uid)))
            c.execute(t["tenant_memberships"].insert().values(tenant_id=tid,user_id=uid,role="MEMBER"))
            c.execute(t["project_memberships"].insert().values(project_id=other if role=="FOREIGN" else project,
                tenant_id=tid,user_id=uid,role="OPERATOR" if role=="FOREIGN" else role))
    now=int(time.time())
    tokens={r:jwt.encode({"sub":str(uid),"iss":config.issuer,"aud":config.audience,
        "iat":now,"nbf":now,"exp":now+300,"role":"ADMIN"},config.key,algorithm="HS256") for r,uid in users.items()}
    auth=Path(os.environ["TRACEFAULT_BROWSER_AUTH"])
    fd=os.open(auth,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w") as f:json.dump({"tokens":tokens,"project":str(project),"foreign_project":str(other)},f)
    app=create_app(engine,config,workbench=Settings(store,wakeups,"a"*64))
    mount_workbench(app,os.environ["TRACEFAULT_BROWSER_STATIC"])
    stopped=threading.Event()
    worker=jobs.Worker(engine,wakeups,"browser-worker",lambda e,l:handle(e,l,store))
    def loop():
        while not stopped.wait(.1):
            try:worker.tick()
            except Exception:print("browser worker cycle failed",flush=True)
    thread=threading.Thread(target=loop,daemon=True);thread.start()
    try:uvicorn.run(app,host="127.0.0.1",port=8765,access_log=False)
    finally:
        stopped.set();thread.join(timeout=3);redis.close();engine.dispose()
if __name__=="__main__":main()
