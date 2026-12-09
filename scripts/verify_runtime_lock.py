"""Check the installed dependency set against the frozen version lock."""
from importlib.metadata import distributions
from pathlib import Path
import re,sys
def normalize(name): return re.sub(r"[-_.]+","-",name).lower()
expected={}
for line in Path(sys.argv[1]).read_text().splitlines():
    if line.strip() and not line.startswith("#"):
        name,version=line.split("==");expected[normalize(name)]=version
actual={normalize(d.metadata["Name"]):d.version for d in distributions()}
actual.pop("tracefault",None)
assert actual==expected,{"missing":sorted(expected.keys()-actual.keys()),"extra":sorted(actual.keys()-expected.keys()),"mismatch":sorted(k for k in expected.keys()&actual.keys() if expected[k]!=actual[k])}
print("locked_distributions_verified="+str(len(expected)))
