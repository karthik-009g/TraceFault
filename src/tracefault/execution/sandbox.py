"""Disposable Linux container execution, no host mounts or external networking.

Only trusted, locally preloaded image IDs may execute. Docker daemon access is
a privileged service boundary; never expose this runner as an arbitrary API.
"""
from dataclasses import dataclass
import json
import re
import selectors
import subprocess
import time
from uuid import uuid4

class SandboxError(RuntimeError): pass
class SandboxCancelled(SandboxError): pass
class SandboxTimeout(SandboxError): pass
class SandboxOutputLimit(SandboxError): pass

@dataclass(frozen=True)
class Limits:
    memory_mb:int=128
    cpu_millis:int=500
    pids:int=32
    timeout_seconds:int=10
    output_bytes:int=65536
    def __post_init__(self):
        for key,lo,hi in (("memory_mb",32,1024),("cpu_millis",100,2000),("pids",8,128),("timeout_seconds",1,300),("output_bytes",1024,1048576)):
            v=getattr(self,key)
            if type(v) is not int or not lo<=v<=hi: raise ValueError("invalid "+key)

@dataclass(frozen=True)
class Result:
    exit_code:int
    output:bytes
    container_name:str

def _docker(*args,timeout=20,check=True):
    try:
        return subprocess.run(["docker",*args],capture_output=True,check=check,timeout=timeout)
    except (subprocess.SubprocessError,OSError) as exc:
        raise SandboxError("docker operation failed: "+args[0]) from exc

def _remove(name):
    # rm -f kills the process even if the attached client is gone.
    r=_docker("rm","-f",name,check=False)
    if r.returncode and b"No such container" not in r.stderr:
        raise SandboxError("container cleanup failed")

class Sandbox:
    def __init__(self,allowed_images):
        self.allowed=frozenset(allowed_images)
        if not self.allowed or any(not re.fullmatch(r"sha256:[0-9a-f]{64}",x) for x in self.allowed):
            raise ValueError("trusted local image IDs required")
    def run(self,image,argv,limits=Limits(),*,cancelled=lambda:False,run_id=None,lease_token=None):
        if image not in self.allowed: raise SandboxError("image not allowlisted")
        if not isinstance(argv,(list,tuple)) or not argv or len(argv)>64 or any(type(a) is not str or not a or "\0" in a or len(a)>4096 for a in argv):
            raise ValueError("invalid command")
        if cancelled(): raise SandboxCancelled("cancelled before creation")
        name="tracefault-sandbox-"+uuid4().hex
        labels=["--label","tracefault.sandbox=1","--label","tracefault.created="+str(int(time.time()))]
        if run_id is not None: labels += ["--label","tracefault.run="+str(run_id)]
        if lease_token is not None: labels += ["--label","tracefault.lease="+str(lease_token)]
        process=None
        try:
            _docker("create","--name",name,*labels,"--pull","never","--network","none","--read-only",
                "--user","65534:65534","--cap-drop","ALL","--security-opt","no-new-privileges",
                "--memory",f"{limits.memory_mb}m","--memory-swap",f"{limits.memory_mb}m",
                "--cpus",str(limits.cpu_millis/1000),"--pids-limit",str(limits.pids),
                "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=16m","--ipc","none",
                "--log-driver","none","--entrypoint",argv[0],image,*argv[1:])
            if cancelled(): raise SandboxCancelled("cancelled before start")
            # Inspect actual applied controls before execution.
            inspect=json.loads(_docker("inspect",name).stdout)[0]
            cfg=inspect["HostConfig"]
            if (cfg["NetworkMode"]!="none" or not cfg["ReadonlyRootfs"] or cfg["Privileged"]
                or cfg["Memory"]!=limits.memory_mb*1024*1024 or cfg["MemorySwap"]!=cfg["Memory"]
                or cfg["NanoCpus"]!=limits.cpu_millis*1000000 or cfg["PidsLimit"]!=limits.pids
                or inspect["Config"]["User"]!="65534:65534" or "ALL" not in cfg["CapDrop"]
                or cfg["Binds"] or inspect["Mounts"] or "no-new-privileges" not in cfg["SecurityOpt"]):
                # tmpfs may appear as a mount on some engines; fail closed if policy differs.
                raise SandboxError("applied container controls differ")
            process=subprocess.Popen(["docker","start","-a",name],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            deadline=time.monotonic()+limits.timeout_seconds
            output=bytearray()
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout,selectors.EVENT_READ)
                while True:
                    if cancelled(): raise SandboxCancelled("execution cancelled")
                    if time.monotonic()>=deadline: raise SandboxTimeout("execution deadline exceeded")
                    events=selector.select(.05)
                    if not events:
                        if process.poll() is not None: break
                        continue
                    chunk=process.stdout.read1(8192)
                    if not chunk: break
                    if len(output)+len(chunk)>limits.output_bytes: raise SandboxOutputLimit("output budget exceeded")
                    output.extend(chunk)
            process.wait(timeout=2)
            state=json.loads(_docker("inspect",name).stdout)[0]["State"]
            if state["Running"] or state.get("Error"): raise SandboxError("container state unavailable")
            if state.get("OOMKilled"): raise SandboxError("container memory budget exceeded")
            return Result(state["ExitCode"],bytes(output),name)
        finally:
            # Detach and close the output stream before asking the daemon to
            # remove the container. A flooded attached pipe can otherwise
            # block the daemon's forced-removal path.
            try:
                if process is not None:
                    if process.poll() is None: process.kill()
                    process.stdout.close()
                    process.wait(timeout=5)
            finally:
                _remove(name)

def reap_stale(is_stale,minimum_age=60):
    """Reconcile only labeled containers on this dedicated daemon."""
    removed=0
    ids=_docker("ps","-aq","--filter","label=tracefault.sandbox=1").stdout.decode().split()
    for ident in ids:
        info=json.loads(_docker("inspect",ident).stdout)[0]
        labels=info["Config"]["Labels"]
        if time.time()-int(labels["tracefault.created"])>=minimum_age and is_stale(labels.get("tracefault.run"),labels.get("tracefault.lease")):
            _remove(ident);removed+=1
    return removed

def run_leased(engine,lease,sandbox,image,argv,limits=Limits()):
    """Stop on cancelled/revoked/expired ownership; fail closed on DB errors.

    The caller's lease must cover the execution deadline or be heartbeated
    by a separate supervisor. No implicit extension of an expired lease.
    """
    from tracefault.execution import jobs
    def cancelled():
        try:
            with engine.begin() as conn:
                _,run,_=jobs._fence(conn,lease)
                return run["status"]!="RUNNING"
        except Exception:
            return True
    return sandbox.run(image,argv,limits,cancelled=cancelled,
                       run_id=lease.run_id,lease_token=lease.token)
