"""Sequential Ollama evaluation using frozen public controls and a fresh evidence directory."""

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path

from .fresh import CASES, OUT, job
from .real import ids


def summarize(dest, audit):
    events = [json.loads(line) for line in audit.read_text().splitlines()]
    rows = []
    for n, (_, _, _, hidden) in CASES.items():
        row = json.loads((dest / f"{n}.json").read_text())
        controls = json.loads((OUT / str(n) / "controls.json").read_text())
        assert controls["ready"] and controls["facts"]["base"] == row["revision"]
        assert not row["guided"] and row["generator"] == "qwen3.5:9b-mlx"
        log = [e for e in events if e["run_id"] == row["run_id"]]
        assert log[-1]["event"] == "INDEPENDENT"
        requests = [e for e in log if e["event"] == "request"]
        names = [
            f.name for f in ast.parse(hidden).body if isinstance(f, ast.FunctionDef)
        ]
        for req in requests:
            packet = req["rendered_user_prompt"]
            ctx = json.loads(packet)["context"]
            assert ctx["autonomous"] and "diagnostic_observation" not in ctx
            assert not any(s in packet for s in [*names, controls["facts"]["fix"]])
        row.update(
            source=controls["facts"]["url"],
            requests=len(requests),
            contracts=[r["contract"] for r in requests],
            visible=[e["passed"] for e in log if e["event"] == "SANDBOX"],
            location=[e["path"] for e in log if e["event"] == "LOCALIZED"],
            configured_max_tokens=row.pop("max_tokens"),
            num_ctx=8192,
            think=False,
            num_predict=[256 if r["contract"] == "Review" else 600 for r in requests],
            held_out=None,
        )
        if row["state"] == "REPORTED":
            report = dest / "reports" / row["run_id"]
            assert (
                hashlib.sha256((report / "change.diff").read_bytes()).hexdigest()
                == row["patch_sha256"]
            )
            results = ids(report)
            assert [t[0] for t in results] == [
                t[0] for t in controls["records"][2]["tests"]
            ]
            row["held_out"] = {name: dict(results)[name] == 0 for name in names}
            assert row["independent"] == all(count == 0 for _, count in results)
        rows.append(row)
    with (dest / "summary.json").open("x") as stream:
        json.dump(rows, stream, indent=2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run")
    name = parser.parse_args().run
    if not name.isascii() or not name.isalnum():
        parser.error("Use a new alphanumeric run ID")
    dest = OUT.parent / "experiments" / name
    dest.mkdir(parents=True, exist_ok=False)
    audit = Path(".qa") / name / "events.jsonl"
    audit.parent.mkdir(exist_ok=True, parents=True)
    audit.touch(mode=0o600, exist_ok=False)
    os.environ["AUDIT"] = str(audit.resolve())
    for n in CASES:
        job(n, True, dest, local=True)
    summarize(dest, audit)


if __name__ == "__main__":
    main()
