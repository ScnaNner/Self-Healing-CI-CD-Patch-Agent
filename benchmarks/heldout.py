"""Offline controls on three preselected historical bugs. No LLM or reference patch in the visible tests."""

import asyncio
import json
import tarfile
import tempfile
from pathlib import Path

from .real import CACHE, OUT, DockerRunner, ids, read, sha

POOL = json.loads(Path("benchmarks/real_cases/pool.json").read_text())[:3]


def stage_case(root, row, fixed, visible):
    repo, n, base, fix, target = row
    files = read(base)
    gold = read(fix)
    if fixed:
        files[target] = gold[target]
    if n == 329:
        files["src/humanize/_version.py"] = b'__version__="0+control"\n'
        test = "tests/test_filesize.py"
        data = gold[test].decode()
        if visible:
            data = "".join(
                line
                for line in data.splitlines(True)
                if "([999999999" not in line
                and "([1024**" not in line
                and "        # " not in line
            )
    else:
        files["src/_black_version.py"] = b'version="25.0.0"\n'
        with tarfile.open(CACHE / f"{base}.tar.gz") as t:
            for member in t:
                for name in ["Grammar.txt", "PatternGrammar.txt"]:
                    path = "src/blib2to3/" + name
                    if member.name.endswith("/" + path):
                        files[path] = t.extractfile(member).read()
        test = "tests/test_ranges_case.py"
        key = next(
            p for p in gold if "cases/line_ranges" in p and gold[p] != files.get(p)
        )
        content = gold[key].decode()
        before, sep, after = content.partition("\n# output\n")
        expected = after.lstrip("\n") if sep else before
        ranges = [(4, 4), (18, 18)] if n == 5703 else [(6, 7)]
        data = f"""import black
def test_ranges():
    src={before!r}
    expected={expected!r}
    assert black.format_str(src,mode=black.Mode(),lines={ranges!r}) == expected
"""
        if not visible:
            data += (
                """def test_other_names():
    rename=lambda s:s.replace("fetch","gather_data").replace("Foo","Demo")
"""
                + f"""    assert black.format_str(rename({before!r}),mode=black.Mode(),lines={ranges!r}) == rename({expected!r})
"""
            )
    for path, raw in files.items():
        if not path.startswith("src/"):
            continue
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
    (root / "tests").mkdir()
    (root / test).write_text(data)
    return sha(data.encode())


async def controls():
    for row in POOL:
        repo, n, base, fix, path = row
        records = []
        for fixed, visible in [(False, False), (True, False), (False, True)]:
            for k in range(2):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp).resolve()
                    digest = stage_case(root, row, fixed, visible)
                    out = OUT / f"{n}-{fixed}-{visible}-{k}"
                    runner = DockerRunner(evidence=out, real=True)
                    r = await runner.run(root, path, (root / path).read_text())
                    print(
                        n,
                        fixed,
                        visible,
                        r["tests"],
                        r["failed_or_skipped"],
                        flush=True,
                    )
                    records.append(
                        dict(
                            fixed=fixed,
                            visible=visible,
                            tests=ids(out),
                            test_hash=digest,
                            image=runner.client.images.get(runner.image).id,
                            passed=r["passed"],
                            exit=r["sandbox_exit_code"],
                        )
                    )
        ready = (
            all(records[i] == records[i + 1] for i in (0, 2, 4))
            and [r["exit"] for r in records] == [1, 1, 0, 0, 1, 1]
            and records[2]["passed"]
            and [x[0] for x in records[0]["tests"]]
            == [x[0] for x in records[2]["tests"]]
        )
        (OUT / f"{n}.json").write_text(
            json.dumps(
                dict(
                    ready=ready,
                    case=row,
                    archives=[
                        sha((CACHE / f"{s}.tar.gz").read_bytes()) for s in [base, fix]
                    ],
                    records=records,
                ),
                indent=2,
            )
        )


if __name__ == "__main__":
    asyncio.run(controls())
