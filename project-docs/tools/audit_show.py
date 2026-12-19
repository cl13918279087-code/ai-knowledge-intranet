import json, sys
from pathlib import Path

d = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for key in sys.argv[2:]:
    print(f"===== {key} =====")
    val = d.get(key)
    if isinstance(val, list):
        for v in val:
            print(v)
    else:
        print(val)
    print()
