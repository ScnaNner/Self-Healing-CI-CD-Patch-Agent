import json
from pathlib import Path

modules = {}
for file in Path("mutants/src").rglob("*.py.meta"):
    codes = json.loads(file.read_text())["exit_code_by_key"]
    if codes:
        modules[file.name[:-5]] = dict(
            total=len(codes),
            killed=sum(code == 1 for code in codes.values()),
            remaining=[n for n, v in codes.items() if v != 1],
        )
print(modules)
assert len(modules) == 4
Path("benchmarks/results/mutation.json").write_text(json.dumps(modules, indent=2))
