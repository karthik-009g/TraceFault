"""Compose verification executed inside the API container; no credential output."""
import json,urllib.request,urllib.error,time
from tracefault.runtime import settings,PROJECT,token,connect,demo_status
url,_,config,root=settings()
engine=connect(url)
try:
    deadline=time.monotonic()+45
    while True:
        state=demo_status(engine,root)
        if state["run_status"] in {"COMPLETED","FAILED_INFRA","PARTIAL","CANCELLED"}: break
        if time.monotonic()>deadline: raise RuntimeError("startup smoke did not terminate")
        time.sleep(.5)
    assert state["run_status"]=="COMPLETED" and state["job_status"]=="DONE"
    assert state["mode"]=="FIXTURE" and state["provenance"]=="SYNTHETIC_FIXTURE"
    assert state["cases"]==state["verified_artifacts"]==state["attempts"]==1 and state["verdict"]=="PASS"
    print("synthetic_startup_result="+json.dumps(state,sort_keys=True))
    endpoint="http://127.0.0.1:8000"
    with urllib.request.urlopen(endpoint+"/ready",timeout=5) as response:
        assert json.load(response)["ready"] is True
    project_url=endpoint+"/api/v1/projects/"+str(PROJECT)
    try: urllib.request.urlopen(project_url,timeout=5)
    except urllib.error.HTTPError as exc: assert exc.code==401
    else: raise AssertionError("unauthenticated API unexpectedly allowed")
    with urllib.request.urlopen(urllib.request.Request(project_url,headers={"Authorization":"Bearer "+token(config)}),timeout=5) as response:
        assert json.load(response)["slug"]=="synthetic-foundation"
    print("actual_authenticated_api_verified=true")
finally: engine.dispose()
