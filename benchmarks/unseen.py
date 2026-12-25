"""Four new parent/fix controls with visible and withheld regression examples."""

import json
import tarfile
import tempfile
from pathlib import Path

from .pilot import run_case
from .real import DockerRunner, ids, sha

CACHE = Path(".qa/new")
OUT = Path("benchmarks/results/unseen-qwen4")
CASES = {
    1678: (
        "attrs0",
        "src/attr/_funcs.py",
        """import attr, weakref
@attr.s
class C:
    x=attr.ib()
    y=attr.ib()
def test_proxy():
    target=C(1,2)
    proxy=weakref.proxy(target)
    assert attr.asdict(C(proxy,None))=={"x":{"x":1,"y":2},"y":None}
""",
        """def test_nested():
    target=C(3,4)
    proxy=weakref.proxy(target)
    assert attr.asdict(C([proxy],None))=={"x":[{"x":3,"y":4}],"y":None}
""",
    ),
    1259: (
        "babel74",
        "babel/messages/extract.py",
        """from babel.messages import extract
from io import BytesIO
def messages(code):
    return [row[1] for row in extract.extract("python",BytesIO(code),{"_":None},[],{})]
def test_bytes():
    assert messages(b"_(b'foo')\\n_('hello')")==["hello"]
""",
        """def test_mixed():
    assert messages(b"_('first')\\n_(b'bar')\\n_('last')")==["first","last"]
""",
    ),
    82: (
        "boltons82",
        "boltons/iterutils.py",
        """from boltons.iterutils import backoff
import pytest
def test_equal():
    assert backoff(5,5,factor=1.0)==[5.0]
""",
        """def test_count():
    assert backoff(2,10,count=3,factor=1.0)==[2.0]*3
def test_impossible():
    with pytest.raises(ValueError):
        backoff(1,10,factor=1.0)
""",
    ),
    508: (
        "python-semver36",
        "src/semver/version.py",
        """from semver import Version
import pytest
class Index:
    def __init__(self,value):
        self.value=value
    def __index__(self):
        return self.value
def test_index():
    assert Version.parse("1.2.3")[Index(1)]==2
""",
        """def test_slice():
    assert Version.parse("3.4.5")[Index(0):Index(2)]==(3,4)
def test_negative():
    with pytest.raises(IndexError):
        Version.parse("1.2.3")[Index(-1)]
def test_type():
    with pytest.raises(TypeError):
        Version.parse("1.2.3")[1.0]
""",
    ),
}


def job(
    n,
    live,
    dest=OUT,
    *,
    cases=CASES,
    cache=CACHE,
    controls_root=OUT,
    blind=False,
    local=False,
):
    key, target, visible, extra = cases[n]
    meta = json.loads((cache / (key + ".meta")).read_text())
    rev = meta["parents"][0]["sha"]
    path = target if target.startswith("src/") else "src/" + target
    archives = [cache / (key + str(i) + ".tgz") for i in range(2)]
    folder = controls_root / str(n)
    folder.mkdir(parents=True, exist_ok=True)

    def stage(root, public, fixed=False):
        prefix = target.split("/")[0] + "/"
        with tarfile.open(archives[int(fixed)]) as tar:
            for m in tar:
                f = "/".join(m.name.split("/")[1:])
                if (
                    not m.isfile()
                    or not f.startswith(prefix)
                    or ".." in f
                    or not f.endswith(".py")
                ):
                    continue
                dst = root / "src" / f.removeprefix("src/")
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(tar.extractfile(m).read())
        (root / "tests").mkdir()
        test = visible + ("" if public else extra)
        (root / "tests/test_regression.py").write_text(test)
        return sha(test.encode())

    manifest = folder / "controls.json"
    facts = dict(
        base=rev,
        fix=meta["sha"],
        url=meta["html_url"],
        hashes=[sha(f.read_bytes()) for f in archives],
    )
    if live:
        controls = json.loads(manifest.read_text())
        assert (
            controls["facts"] == facts
            and controls["ready"]
            and not (dest / f"{n}.json").exists()
        )
        return run_case(
            True,
            n,
            stage,
            controls["records"],
            rev,
            None if blind else path,
            folder / "visible/pytest.log",
            dest=dest,
            local=local,
        )
    records = []
    for label, public, fixed in [
        ("base", False, False),
        ("fixed-visible", True, True),
        ("fixed", False, True),
        ("visible", True, False),
    ]:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            h = stage(root, public, fixed)
            runner = DockerRunner(real=True, evidence=folder / label)
            image = next(
                i["Id"]
                for i in runner.client.api.images()
                if runner.image in (i.get("RepoTags") or [])
            )
            r = runner.execute(root, path, (root / path).read_text())
            records.append(
                dict(
                    test_hash=h,
                    tests=ids(folder / label),
                    image=image,
                    exit=r["sandbox_exit_code"],
                    passed=r["passed"],
                )
            )
    ready = [r["exit"] for r in records] == [1, 0, 0, 1] and len(
        records[-1]["tests"]
    ) == 1
    print(n, ready, [r["exit"] for r in records], flush=True)
    manifest.write_text(
        json.dumps(dict(facts=facts, records=records, ready=ready), indent=2)
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["live", "controls"])
    parser.add_argument("cases", type=int, nargs="+", choices=CASES)
    parser.add_argument("--run")
    args = parser.parse_args()
    dest = OUT
    if args.run:
        if args.mode != "live" or not args.run.isascii() or not args.run.isalnum():
            parser.error("use an alphanumeric live run identifier")
        dest = OUT.parent / ("unseen-qwen4-" + args.run)
    for n in args.cases:
        job(n, args.mode == "live", dest)
