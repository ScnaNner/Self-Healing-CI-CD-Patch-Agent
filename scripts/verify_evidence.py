"""Check the precise replay cohort against the append-only log and saved diffs."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

base = Path("benchmarks/results/replay")
cases = json.loads((base / "cases.json").read_text())
events = defaultdict(list)
for line in (
    Path("docs/prompt_logs/runtime_agent_audit_log.jsonl").read_text().splitlines()
):
    row = json.loads(line)
    events[row["run_id"]].append(row)
assert len(cases) == 50 and {c["case"] for c in cases} == set(range(1, 51))
for case in cases:
    run = case["run_id"]
    trace = events[run]
    assert trace[0]["event"] == "BASELINE" and trace[0]["sandbox_exit_code"] == 1
    assert trace[-1]["event"] == "REPORTED"
    assert trace[-1]["outcome"]["seconds"] == case["seconds"]
    assert trace[-2]["event"] == "SANDBOX_VERIFIED"
    assert sum(t["event"] == "request" for t in trace) == case["k"]
    folder = base / "reports" / run
    report = json.loads((folder / "report.json").read_text())
    digest = hashlib.sha256((folder / "change.diff").read_bytes()).hexdigest()
    gate = [t for t in trace if t["event"] == "GUARDRAIL_AUDITED"][-1]
    assert gate["opa_result"] and not gate["ast_violations"]
    assert (
        gate["patch_sha256"]
        == digest
        == case["patch_sha256"]
        == report["TSR"]["patch_sha256"]
    )
    assert report["TSR"]["passed"] and report["TIR"]["incident_id"] == "TIR-" + run
print("All 50 baseline, request, decision, digest and test records agree.")
