"""Supplemental boundary checks. Keep these separate from pinned test scores."""

import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path

from .heldout import POOL, DockerRunner, read, stage_case

TESTS = """
import humanize
import pytest

@pytest.mark.parametrize("value,binary,fmt,expected", [
    (999000,False,"%.1f","999.0 kB"),
    (-999000,False,"%.1f","-999.0 kB"),
    (999900,False,"%.1f","999.9 kB"),
    (999990,False,"%.1f","1.0 MB"),
    (999990,False,"%.2f","999.99 kB"),
    (1024**2-1024,True,"%.1f","1023.0 KiB"),
    (1024**2-1,True,"%.1f","1.0 MiB"),
])
def test_rounding(value,binary,fmt,expected):
    assert humanize.naturalsize(value, binary=binary, format=fmt) == expected
"""


def range_suite(row):
    tests = ["import black"]
    for name, data in read(row[2]).items():
        if "/cases/line_ranges" not in name:
            continue
        before, sep, after = data.decode().partition("\n# output\n")
        expected = after.lstrip("\n") if sep else before
        ranges = [
            (int(a), int(b))
            for a, b in re.findall(r"--line-ranges=(\d+)-(\d+)", before.splitlines()[0])
        ]
        assert ranges
        tests.append(
            f"def test_{Path(name).stem}():\n    assert black.format_str({before!r},mode=black.Mode(),lines={ranges!r}) == {expected!r}"
        )
    return "\n".join(tests)


async def check(folder, number=329):
    row = next(x for x in POOL if x[1] == number)
    result = json.loads((folder / f"{number}.json").read_text())
    run = result["run_id"]
    assert result["state"] == "REPORTED" and result["revision"] == row[2]
    trace = [
        json.loads(line)
        for line in Path("docs/prompt_logs/runtime_agent_audit_log.jsonl")
        .read_text()
        .splitlines()
        if run in line
    ]
    dto = [e["validated_dto"] for e in trace if e["event"] == "validated"][-1]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        stage_case(root, row, False, True)
        path = row[4]
        src = (root / path).read_text()
        candidate = src.replace(
            dto["original_code_block"], dto["patched_code_block"], 1
        )
        from self_healing_agent.guardrails.opa_evaluator import changes

        from .real import sha

        diff, _ = changes(path, src, candidate, dto["confidence_score"])
        assert sha(diff.encode()) == result["patch_sha256"]
        if number == 329:
            (root / "tests/test_filesize.py").write_text(TESTS)
        else:
            (root / "tests/test_ranges_case.py").write_text(range_suite(row))
        dest = folder / "supplemental" / run
        if dest.exists():
            raise FileExistsError(dest)
        if number != 329:
            control = await DockerRunner(evidence=dest / "base", real=True).run(
                root, path, src
            )
            print("base", control["tests"], control["failed_or_skipped"])
        checks = await DockerRunner(evidence=dest, real=True).run(root, path, candidate)
        (dest / "checks.json").write_text(json.dumps(checks, indent=2))
        print(checks["tests"], checks["failed_or_skipped"])


if __name__ == "__main__":
    asyncio.run(
        check(Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 329)
    )
