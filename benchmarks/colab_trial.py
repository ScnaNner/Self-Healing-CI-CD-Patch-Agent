"""Run a smoke test or the full suite against the loopback Colab tunnel."""

import argparse
import asyncio
import csv
import json
import time
from pathlib import Path

from self_healing_agent.config import Settings
from self_healing_agent.sandbox.docker_runner import DockerRunner
from self_healing_agent.telemetry.space_metrics import summarize

from .run_benchmarks import evaluate


async def main(full=False):
    cfg = Settings(
        _env_file=None,
        llm_provider="local",
        llm_base_url="http://localhost:1234/v1",
        llm_model_name="qwen4-35b-a3b",
        llm_api_key="lm-studio",
        llm_max_tokens=4096,
        llm_timeout=42,
        decoding="schema",
        publish=False,
    )
    out = Path("benchmarks/results/colab") / str(time.time_ns())
    out.mkdir(parents=True)
    cases = json.loads(Path("benchmarks/cases/suite.json").read_text())
    runner = DockerRunner()
    slots = asyncio.Semaphore(4)
    print(out, flush=True)

    async def trial(n):
        async with slots:
            row = await evaluate(cases[n - 1], cfg, runner, True, out, defer_judge=True)
        row.update(
            generator=cfg.llm_model_name,
            max_tokens=cfg.llm_max_tokens,
            reasoning_effort=cfg.llm_reasoning_effort,
        )
        print(row, flush=True)
        (out / f"case-{n}.json").write_text(json.dumps(row, indent=2))
        return row

    numbers = range(1, len(cases) + 1) if full else (1, 17, 34, 41)
    start = time.monotonic()
    rows = await asyncio.gather(*(trial(n) for n in numbers))
    summary = summarize(rows)
    summary.update(
        wall_seconds=time.monotonic() - start, workers=4, deadline_s=cfg.deadline
    )
    (out / "cases.json").write_text(json.dumps(rows, indent=2))
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    with (out / "cases.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, sorted(set().union(*(r.keys() for r in rows))))
        writer.writeheader()
        writer.writerows(rows)
    print(summary, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true", help="run all benchmark cases")
    asyncio.run(main(parser.parse_args().full))
