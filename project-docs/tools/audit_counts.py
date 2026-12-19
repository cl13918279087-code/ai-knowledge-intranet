import json
from pathlib import Path

d = json.loads(Path("audit_result.json").read_text(encoding="utf-8"))
h = d["hits"]
for k, v in h.items():
    files = {x.split(":")[0] for x in v}
    print(f"{k}: {len(v)} hits / {len(files)} files")
print("endpoints:", d["endpoints_count"])
print("bare_open:", d["bare_open_count"])
print("tests:", d["tests_count"], "ci:", d["ci"])
