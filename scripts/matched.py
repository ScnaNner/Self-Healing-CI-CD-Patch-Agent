"""Run paired, alternating groups in separate Python interpreters."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPLAY = "--replay" in sys.argv
OUT = ROOT / "benchmarks/results" / ("paired_replay" if REPLAY else "matched")
if REPLAY:
    sys.argv.remove("--replay")
LOCAL = "--local" in sys.argv
if LOCAL:
    if REPLAY:
        raise ValueError("Choose either local or replay")
    sys.argv.remove("--local")
    OUT = ROOT / "benchmarks/results/local_pair"
MODEL = "qwen3.5:9b-mlx" if LOCAL else "qwen4-35b-a3b"


async def batch(version, ids):
    from benchmarks.run_benchmarks import evaluate
    from self_healing_agent.config import Settings
    from self_healing_agent.sandbox.docker_runner import DockerRunner
    from self_healing_agent.telemetry.space_metrics import summarize

    dst = OUT / version
    dst.mkdir(parents=True, exist_ok=True)
    cfg = Settings(
        _env_file=None,
        llm_provider="local",
        llm_base_url="http://127.0.0.1:11434" if LOCAL else "http://localhost:1234/v1",
        llm_api_key="" if LOCAL else "lm-studio",
        llm_model_name=MODEL,
        llm_max_tokens=4096,
        llm_timeout=42,
        decoding="ollama" if LOCAL else "schema",
        publish=False,
        audit=ROOT / "docs/prompt_logs/runtime_agent_audit_log.jsonl",
    )
    cases = json.loads(Path("benchmarks/cases/suite.json").read_text())
    runner = DockerRunner()

    async def one(i):
        f = dst / f"case-{i}.json"
        if f.exists():
            return
        r = await evaluate(cases[i - 1], cfg, runner, not REPLAY, dst, defer_judge=True)
        r.update(generator="replay" if REPLAY else MODEL, version=version)
        f.write_text(json.dumps(r, indent=2))
        print(version, i, r["state"], r["seconds"], flush=True)

    if LOCAL:
        for i in ids:
            await one(int(i))
    else:
        await asyncio.gather(*(one(int(i)) for i in ids))
    rows = sorted(
        (json.loads(f.read_text()) for f in dst.glob("case-*.json")),
        key=lambda r: r["case"],
    )
    (dst / "cases.json").write_text(json.dumps(rows, indent=2))
    (dst / "summary.json").write_text(json.dumps(summarize(rows), indent=2))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(batch(sys.argv[1], sys.argv[2:]))
    else:
        import tempfile
        import zipfile

        import httpx

        subprocess.run(["shasum", "-a", "256", "-c", "V1.sha256"], check=True)
        if LOCAL:
            with httpx.Client(trust_env=False, timeout=30) as c:
                models = c.get("http://127.0.0.1:11434/api/tags").json()["models"]
                if MODEL not in {m["name"] for m in models}:
                    raise RuntimeError("Local model unavailable")
        elif not REPLAY:
            with httpx.Client(trust_env=False, timeout=20) as c:
                assert MODEL in {
                    x["id"]
                    for x in c.get("http://localhost:1234/v1/models").json()["data"]
                }
        frozen = tempfile.TemporaryDirectory()
        with zipfile.ZipFile("V1-frozen.zip") as z:
            for name in z.namelist():
                if name.startswith(("src/", "policies/", "prompts/", "benchmarks/")):
                    z.extract(name, frozen.name)
        for file in [
            "benchmarks/cases/suite.json",
            "policies/cicd_patch_guardrail.rego",
        ]:
            if (ROOT / file).read_bytes() != (Path(frozen.name) / file).read_bytes():
                raise RuntimeError("Fixture or policy drift")
        for j, start in enumerate(range(1, 51, 4)):
            for v in ["v2", "v1"] if j % 2 else ["v1", "v2"]:
                cwd = ROOT if v == "v2" else Path(frozen.name)
                subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        v,
                        *(["--replay"] if REPLAY else []),
                        *(["--local"] if LOCAL else []),
                        *map(str, range(start, min(start + 4, 51))),
                    ],
                    cwd=cwd,
                    env=dict(os.environ, PYTHONPATH=f"{cwd}:{cwd}/src"),
                    check=True,
                )
