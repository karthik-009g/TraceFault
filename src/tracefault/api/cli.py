"""Thin HTTP CLI; authentication is bearer-only, shared API, no DB bypass."""
import argparse,json,os,sys
from urllib.parse import urlsplit
import httpx

def main(argv=None):
    p=argparse.ArgumentParser(prog="tracefault-workbench")
    p.add_argument("command",choices=["projects","datasets","publish","experiments","experiment","runs","submit","run","metrics","cases","cancel"])
    p.add_argument("--project");p.add_argument("--run");p.add_argument("--file");p.add_argument("--key")
    args=p.parse_args(argv)
    base=os.environ.get("TRACEFAULT_API_URL","http://127.0.0.1:8000")
    parsed=urlsplit(base)
    if parsed.username or parsed.password or parsed.path not in ("","/") or parsed.query or parsed.fragment or (
        parsed.scheme!="https" and not(parsed.scheme=="http" and parsed.hostname in ("127.0.0.1","::1","localhost"))):
        p.error("HTTPS or loopback API origin required")
    token=os.environ.get("TRACEFAULT_API_TOKEN")
    if not token:p.error("TRACEFAULT_API_TOKEN is required")
    from uuid import UUID
    path="/api/v1/projects";method="GET";body=None;headers={"Authorization":"Bearer "+token}
    if args.command!="projects":
        try:path+="/"+str(UUID(args.project))
        except (ValueError,TypeError,AttributeError):p.error("--project UUID required")
        if args.command in ("datasets","publish"):path+="/datasets"
        elif args.command in ("experiments","experiment"):path+="/experiments"
        else:path+="/runs"
    if args.command in ("run","metrics","cases","cancel"):
        try:path+="/"+str(UUID(args.run))
        except (ValueError,TypeError,AttributeError):p.error("--run UUID required")
        if args.command!="run":path+="/"+args.command
    if args.command in ("publish","experiment","submit","cancel"):
        method="POST"
        if not args.file:p.error("--file JSON required")
        with open(args.file,encoding="utf-8") as f:body=json.load(f)
        if args.command in ("experiment","submit"):
            if not args.key:p.error("--key required")
            headers["Idempotency-Key"]=args.key
    try:
        with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
            response=client.request(method,base.rstrip("/")+path,headers=headers,json=body)
        print(json.dumps(response.json(),indent=2,ensure_ascii=False))
        return 0 if response.is_success else 1
    except (httpx.HTTPError,ValueError):
        print("API unavailable or invalid response",file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
