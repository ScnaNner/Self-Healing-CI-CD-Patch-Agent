"""Reproduce pinned upstream failures, then exercise signed local CI."""

import asyncio
import hashlib
import json
import tarfile
import tempfile
from pathlib import Path

from defusedxml import ElementTree

from self_healing_agent.diagnostics.exports import diagnose
from self_healing_agent.sandbox.docker_runner import DockerRunner

OUT = Path("benchmarks/results/real")
CACHE = Path(".qa/real")
PILOT = (
    "8059ebe1732c89177709476165f6e87cc76fe1b7",
    "2968d44280a68f775db73ddeb2f2fc6c05edac84",
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(rev):
    archive = CACHE / f"{rev}.tar.gz"
    with tarfile.open(archive) as tar:
        files = {}
        for member in tar:
            if not member.isfile() or not member.name.endswith(".py"):
                continue
            path = Path(*Path(member.name).parts[1:])
            if (
                ".." in path.parts
                or not path.parts
                or path.parts[0] not in ("src", "tests")
            ):
                continue
            files[path.as_posix()] = tar.extractfile(member).read()
    return files


def stage(root, rev, visible=False):
    files = read(rev)
    files["src/humanize/_version.py"] = f'__version__ = "0+{rev[:8]}"\n'.encode()
    test = "tests/test_filesize.py"
    tests = read(PILOT[1])[test]
    if visible:
        tests = tests.replace(b'        (["1", False, False], "1 Byte"),\n', b"")
        assert b'(["1", False, False]' not in tests
    files[test] = tests
    for path, data in files.items():
        if not path.startswith("src/") and path != test:
            continue
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    return sha(tests)


def ids(out):
    tree = ElementTree.fromstring((out / "report.xml").read_bytes())
    return sorted((n.attrib["name"], len(n)) for n in tree.findall(".//testcase"))


async def controls():
    OUT.mkdir(exist_ok=True, parents=True)
    results = []
    for rev, expected, visible in [
        (PILOT[0], 2, False),
        (PILOT[1], 0, False),
        (PILOT[0], 1, True),
    ]:
        for k in range(2):
            with tempfile.TemporaryDirectory() as t:
                root = Path(t).resolve()
                digest = stage(root, rev, visible)
                out = OUT / f"{rev[:8]}-{visible}-{k}"
                runner = DockerRunner(evidence=out)
                path = "src/humanize/filesize.py"
                row = await runner.run(root, path, (root / path).read_text())
                log = (out / "pytest.log").read_text()
                print(
                    rev[:8], visible, row["tests"], row["failed_or_skipped"], flush=True
                )
                assert (
                    row["tests"] > 1
                    and row["failed_or_skipped"] == expected
                    and row["sandbox_exit_code"] == int(bool(expected))
                ), log[-1300:]
                if expected:
                    assert "1.0 Byte" in log and "1 Byte" in log
                if visible:
                    assert diagnose(log, root)["path"] == path
                record = dict(
                    revision=rev,
                    archive=sha((CACHE / f"{rev}.tar.gz").read_bytes()),
                    test_hash=digest,
                    visible=visible,
                    tests=ids(out),
                    image=runner.client.images.get("healing-sandbox:local").id,
                )
                if k:
                    assert record == results[-1]
                results.append(record)
    assert [n for n, _ in results[0]["tests"]] == [n for n, _ in results[2]["tests"]]
    (OUT / "controls.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    asyncio.run(controls())
