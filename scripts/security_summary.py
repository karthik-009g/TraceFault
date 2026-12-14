"""Parse actual scan outputs without exporting matched secret values."""
import argparse,hashlib,json
from collections import Counter
from pathlib import Path
def require(v,msg):
    if not v:raise ValueError(msg)
def read(p):return json.loads(p.read_text(encoding="utf-8"))
def write(p,v):p.write_text(json.dumps(v,sort_keys=True,indent=2)+"\n",encoding="utf-8")
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def secret_metadata(data):
    require(isinstance(data,dict) and isinstance(data.get("Results",[]),list),"invalid secret scan")
    findings=[]
    for r in data.get("Results",[]):
        for s in r.get("Secrets") or []:
            findings.append({"path":r.get("Target"),"rule":s.get("RuleID"),"severity":s.get("Severity"),
                             "start_line":s.get("StartLine"),"end_line":s.get("EndLine")})
    return findings
def scan_summary(d,private):
    scans={};critical=[]
    for name in ("source-dependencies","app-image","postgres-image","redis-image"):
        p=d/(name+".json");raw=read(p)
        require(isinstance(raw.get("Results"),list),"incomplete vulnerability report "+name)
        counts=Counter();targets=[]
        for r in raw["Results"]:
            vulns=r.get("Vulnerabilities") or []
            require(isinstance(vulns,list),"invalid vulnerability result")
            targets.append({"target":r.get("Target"),"type":r.get("Type"),"vulnerabilities":len(vulns)})
            for v in vulns:
                level=v.get("Severity","UNKNOWN");counts[level]+=1
                if level in ("HIGH","CRITICAL"):
                    critical.append({"scan":name,"target":r.get("Target"),"id":v.get("VulnerabilityID"),
                         "package":v.get("PkgName"),"installed":v.get("InstalledVersion"),"fixed":v.get("FixedVersion"),
                         "severity":level,"triage":"UNRESOLVED_REVIEW_REQUIRED"})
        scans[name]={"sha256":digest(p),"counts":dict(counts),"targets":targets}
        if name.endswith("-image"):
            sbom=d/(name+"-sbom.json");raw_sbom=read(sbom)
            require(raw_sbom.get("bomFormat")=="CycloneDX" and isinstance(raw_sbom.get("components"),list) and raw_sbom["components"],"SBOM missing components")
            scans[name]["sbom_components"]=len(raw_sbom["components"]);scans[name]["sbom_sha256"]=digest(sbom)
    clean=secret_metadata(read(private/"source-secrets.json"))
    canary=secret_metadata(read(private/"canary-secrets.json"))
    require(canary,"secret scanner did not detect the synthetic private-key control")
    planted={"Results":[{"Target":"synthetic","Secrets":[{"RuleID":"test","Severity":"HIGH","StartLine":1,"EndLine":1,
             "Match":"SENSITIVE_CANARY","Code":{"Lines":[{"Content":"SENSITIVE_CANARY"}]}}]}]}
    require("SENSITIVE_CANARY" not in json.dumps(secret_metadata(planted)),"secret export leaks raw matches")
    npm=read(d/"npm-audit.json")
    require(isinstance(npm.get("metadata",{}).get("vulnerabilities"),dict) and "error" not in npm,"npm audit incomplete")
    npm_counts=npm["metadata"]["vulnerabilities"]
    write(d/"secret-metadata.json",{"source_findings":clean,"synthetic_canary_detections":len(canary),
          "scope":"CURRENT_TRACKED_SOURCE_NOT_FULL_HISTORY","raw_matches_published":False})
    write(d/"security-summary.json",{"schema":"tf-security-scan-summary-v1","scans":scans,"npm_audit":npm_counts,
          "unresolved_high_critical_records":critical,"source_secret_findings":len(clean),
          "synthetic_secret_control_detected":True,"scan_status":"COMPLETED",
          "release_status":"BLOCKED","release_eligible":False,
          "limitations":["Scanner findings are not exploitability adjudication or proof of security.",
              "Full repository history, other branches, runtime infrastructure and external providers not scanned.",
              "Raw artifact PII and retention enforcement remain outstanding.",
              "No finding automatically dismissed; external approval and independent review outstanding."]})
    print("TF079 scan completed:",json.dumps({"scans":{k:v["counts"] for k,v in scans.items()},
        "npm_audit":npm_counts,"source_secret_findings":len(clean),"high_critical_records":len(critical),"release_status":"BLOCKED"},sort_keys=True))
def main():
    p=argparse.ArgumentParser();p.add_argument("--directory",type=Path,required=True);p.add_argument("--private",type=Path,required=True)
    a=p.parse_args();scan_summary(a.directory,a.private)
if __name__=="__main__":main()
