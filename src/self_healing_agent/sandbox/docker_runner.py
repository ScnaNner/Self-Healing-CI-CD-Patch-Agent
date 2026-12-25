import asyncio
import shutil
import tempfile
from pathlib import Path
from typing import Protocol

import docker
from defusedxml import ElementTree

from self_healing_agent.diagnostics.log_sanitizer import clean


class SandboxRunnerProtocol(Protocol):
    async def run(self, root, path, source) -> dict: ...


def metrics(xml, exit_code):
    root = ElementTree.fromstring(xml)
    cases = root.findall(".//testcase")
    failed = sum(
        len(root.findall(".//" + tag)) for tag in ("failure", "error", "skipped")
    )
    return dict(
        sandbox_exit_code=exit_code,
        tests=len(cases),
        failed_or_skipped=failed,
        passed=exit_code == 0 and len(cases) > 0 and failed == 0,
    )


def stage(root, dest):
    for folder in ("app", "src", "tests"):
        for file in (root / folder).rglob("*"):
            if file.suffix != ".py" and file.relative_to(root).as_posix() not in {
                "src/blib2to3/Grammar.txt",
                "src/blib2to3/PatternGrammar.txt",
            }:
                continue
            if file.resolve() != file.absolute() or not file.is_file():
                raise ValueError("nonregular source")
            out = dest / file.relative_to(root)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, out)
            out.chmod(0o444)


class DockerRunner:
    def __init__(self, client=None, *, evidence=None, real=False):
        self.image = "healing-real:local" if real else "healing-sandbox:local"
        self.evidence = evidence
        self.client = client or docker.from_env()

    async def run(self, root, path, source):
        return await asyncio.to_thread(self.execute, root, path, source)

    def execute(self, root, path, source):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve() / "work"
            out = work.parent / "out"
            out.mkdir()
            out.chmod(0o777)
            stage(root, work)
            target = work / path
            target.chmod(0o644)
            target.write_text(source)
            container = self.client.containers.run(
                self.image,
                environment={"PYTHONPATH": "/work/src:/work"},
                detach=True,
                network_mode="none",
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
                pids_limit=64,
                mem_limit="512m",
                nano_cpus=1000000000,
                read_only=True,
                tmpfs={"/tmp": "rw,noexec,nosuid,size=64m"},
                user="65534:65534",
                volumes={
                    str(work): {"bind": "/work", "mode": "ro"},
                    str(out): {"bind": "/out", "mode": "rw"},
                },
                log_config=docker.types.LogConfig(
                    type="json-file", config={"max-size": "1m", "max-file": "1"}
                ),
            )
            try:
                status = container.wait(timeout=12)["StatusCode"]
                report = out / "report.xml"
                if (
                    report.is_symlink()
                    or not report.is_file()
                    or report.stat().st_size > 2000000
                ):
                    raise ValueError("invalid report")
                if self.evidence:
                    self.evidence.mkdir(parents=True, exist_ok=True)
                    (self.evidence / "report.xml").write_bytes(report.read_bytes())
                    (self.evidence / "pytest.log").write_bytes(container.logs(tail=200))
                result = metrics(report.read_bytes(), status)
                if not result["passed"]:
                    result["feedback"] = clean(
                        container.logs(tail=20).decode(errors="replace")
                    )[-1200:]
                return result
            finally:
                container.remove(force=True, v=True)
