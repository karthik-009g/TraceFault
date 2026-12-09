"""Create local-only credentials, never print them or overwrite existing secrets."""
import argparse
import os
import secrets
from pathlib import Path

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--port",type=int,default=8000)
    args=p.parse_args()
    if not 1024<=args.port<=65535: p.error("port must be 1024-65535")
    path=Path(".env")
    try:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError:
        print(".env already exists; preserved")
        return
    with os.fdopen(fd,"w") as stream:
        stream.write("TF_DB_PASSWORD="+secrets.token_hex(24)+"\nTF_JWT_KEY="+secrets.token_hex(32)+"\nTF_PORT="+str(args.port)+"\n")
    print("Created private .env for the synthetic profile")

if __name__=="__main__": main()
