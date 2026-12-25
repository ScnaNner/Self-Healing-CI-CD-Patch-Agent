"""Score sealed repairs on fresh offline copies. Never send outcomes to the provider."""

import asyncio
import json
import random
import sys
import tempfile
from pathlib import Path

from scripts.live_evidence import analyze, load
from self_healing_agent.sandbox.docker_runner import DockerRunner

CASES = load(Path("benchmarks/cases/suite.json"))
INPUTS = [
    ["User(n=-4)", "User(n=123)"],
    *([["''", "'  AAZz  '", "'abrAz'", "'aZz'"]] * 2),
    ["[1,1,1]", "(0,)"],
    ["'A'", "'abab'"],
    ["''", "'aBc'"],
    ["{'z':1,'x':2}", "{1:3}"],
    *([["''", "'az'", "'zza'", "'A'"]] * 3),
    ["'-9'", "'003'", "'err'"],
    ["-1", "None"],
    ["0", "[]", "[1,2]"],
    ["['-3','4']", "['bad']"],
    ["{'id':0}", "{'x':2}"],
    ["{'n':None}", "{'n':-1}"],
    ["'5.5'", "'-2'", "'bad'"],
    ["'aB'", "'0'", "'x'"],
    ["[None,2,'b']", "[1]"],
    ["(0,)", "()"],
    ["[0,3]", "[None]"],
    ["[4,0]", "[None]"],
    ["[-3,-5]", "iter([])"],
    ["iter([])", "[3,-5]"],
    ["None", "-4", "0.5"],
    *([["-2", "0", "1", "9", "10", "12"]] * 5),
    ["[1,2]", "[]", "[-3,7]"],
    ["''", "'abcde'"],
    ["''", "'z'"],
    ["[1,3,2]", "[0,-2,0]"],
    ["[0,0]", "[1,0]"],
    *([["-3", "0", "5", "31", "33"]] * 4),
    ["''", "'baaac'"],
    ["-1.9", "0"],
    ["-1.9", "0"],
    ["0", "2", "-1"],
    ["0", "-1", "6"],
    ["[-2,3]", "[]"],
    ["[1,2,9,4]", "[]"],
    ["'[1,2]'", "'bad'"],
    ["{'a':1}", "[1,False]"],
    ["' a  b '", "'ABC'"],
    ["-0.7", "4.8"],
]
assert len(INPUTS) == len(CASES) == 50


def build(n):
    case = CASES[n - 1]
    values = list(INPUTS[n - 1])
    if n in [26, 27, 28, 29, 30, 36, 37, 38, 39]:
        rng = random.Random(22290035 + n)
        values.extend(str(rng.randint(-99, 99)) for _ in range(5))
    body = (
        case["tests"]
        + """
from src.oracle import repair as reference
from copy import deepcopy
def observe(fn, value):
    arg=deepcopy(value)
    try:
        result=fn(arg)
        return (type(result),result)
    except Exception as exc:
        return (type(exc),)
"""
    )
    for k, x in enumerate(values):
        body += f"\ndef test_independent_{k}():\n    assert observe(repair,{x}) == observe(reference,{x})\n"
    return body, len(values) + 1


async def main(root=None):
    runner = DockerRunner()
    sources = {}
    if root:
        model = load(root / "cases.json")[0]["generator"]
        if model not in {"qwen4-35b-a3b", "qwen3.5:9b-mlx"}:
            raise ValueError("Unexpected live model")
        analyze(final=False, root=root, generator=model, sources=sources)
        runs = {r["case"]: r["run_id"] for r in load(root / "cases.json")}
    slots = asyncio.Semaphore(4)

    async def score(c):
        n = c["id"]
        if root and runs[n] not in sources:
            return dict(case=n, passed=False, reason="unresolved")
        ref = c["source"].replace(c["old"], c["new"])
        candidate = sources[runs[n]][1] if root else ref
        async with slots:
            with tempfile.TemporaryDirectory() as t:
                path = Path(t).resolve()
                for d in ["src", "tests"]:
                    (path / d).mkdir()
                tests, count = build(n)
                (path / "tests/test_checks.py").write_text(tests)
                (path / "src/oracle.py").write_text(ref)
                (path / "src/task.py").write_text(c["source"])
                result = await runner.run(path, "src/task.py", candidate)
                return dict(
                    case=n,
                    passed=result["passed"] and result["tests"] == count,
                    tests=result["tests"],
                    expected=count,
                    failed=result["failed_or_skipped"],
                )

    results = await asyncio.gather(*(score(c) for c in CASES))
    if root:
        for row in results:
            row["run_id"] = runs[row["case"]]
    dest = root or Path("benchmarks/results/matched")
    dest.mkdir(exist_ok=True, parents=True)
    (dest / ("independent.json" if root else "reference.json")).write_text(
        json.dumps(results, indent=2)
    )
    print(
        dest,
        sum(r["passed"] for r in results),
        [r["case"] for r in results if not r["passed"] and "tests" in r],
    )
    if not root:
        assert all(r["passed"] for r in results)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]) if len(sys.argv) > 1 else None))
