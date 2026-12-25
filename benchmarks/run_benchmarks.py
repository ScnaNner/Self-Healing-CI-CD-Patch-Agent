import argparse
import asyncio
import csv
import json
import re
import tempfile
import uuid
from pathlib import Path

from self_healing_agent.config import Settings
from self_healing_agent.llm.client import ChatClient, ReplayClient
from self_healing_agent.llm.orchestrator import Agent
from self_healing_agent.sandbox.docker_runner import DockerRunner
from self_healing_agent.schemas.dto import Failure
from self_healing_agent.telemetry.prompt_logger import PromptAuditLogger
from self_healing_agent.telemetry.space_metrics import summarize

from .llm_judge import judge

PATH = "src/task.py"


class LocalPolicy:
    async def allow(self, facts):
        p = await asyncio.create_subprocess_exec(
            "opa",
            "eval",
            "-f",
            "raw",
            "-d",
            "policies",
            "--stdin-input",
            "data.healing.allow",
            stdin=-1,
            stdout=-1,
        )
        out, _ = await p.communicate(json.dumps(facts).encode())
        if p.returncode:
            raise RuntimeError("OPA failed")
        return out.strip() == b"true"


def replay(case, run, exc, line):
    n = case["id"]
    category = [
        "DEPENDENCY_API_BREAKING_CHANGE",
        "TYPE_MISMATCH_OR_ATTRIBUTE_ERROR",
        "LOGIC_OR_BOUNDARY_REGRESSION",
        "CONFIGURATION_OR_IMPORT_ERROR",
    ][0 if n <= 10 else 1 if n <= 25 else 2 if n <= 40 else 3]
    dto = dict(
        diagnosis="Replace the faulty expression with the fixture reference change.",
        root_cause_category=category,
        ieee829_incident=dict(
            incident_id="TIR-" + run,
            exception_type=exc,
            faulty_file_path=PATH,
            faulty_line_number=line,
            severity="MEDIUM",
        ),
        target_file_path=PATH,
        original_code_block=case["old"],
        patched_code_block=case["new"],
        confidence_score=0.9,
    )
    prefix = []
    if n % 10 == 0:
        prefix.append(json.dumps(dict(dto, confidence_score=0.6)))
    if n % 10 == 5:
        prefix.append(json.dumps(dict(dto, patched_code_block="None")))
    return ReplayClient([*prefix, json.dumps(dto)])


async def evaluate(case, cfg, runner, live, out, *, defer_judge=False):
    n = case["id"]
    run = f"case-{n:02d}-{uuid.uuid4().hex[:10]}"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        for file, data in [
            (PATH, case["source"]),
            ("tests/test_task.py", case["tests"]),
        ]:
            (root / file).parent.mkdir()
            (root / file).write_text(data)
        failed = await runner.run(root, PATH, case["source"])
        if failed["sandbox_exit_code"] != 1 or failed["tests"] != 1:
            raise RuntimeError(f"bad baseline {n} {failed}")
        matched = re.findall(r"\b(\w+Error):?([^\n]*)", failed["feedback"])
        if not matched and re.search(r"^E +assert ", failed["feedback"], re.M):
            matched = [
                (
                    "AssertionError",
                    next(
                        s.strip()
                        for s in failed["feedback"].splitlines()
                        if s.startswith("E ") and "assert " in s
                    ),
                )
            ]
        if not matched:
            raise RuntimeError(failed)
        exc, msg = matched[0]
        line = len(case["source"].splitlines())
        event = Failure(
            conclusion="failure",
            revision="0" * 40,
            log=f"{PATH}:{line}: in repair\n> {case['tests'].splitlines()[-2].strip()}\n{exc}: {msg}",
            dependency_diff="-pydantic==1.10\n+pydantic==2.9.2" if n == 1 else "",
        )
        provider = ChatClient(cfg) if live else replay(case, run, exc, line)
        audit = PromptAuditLogger(cfg.audit, cfg.llm_model_name if live else None)
        await audit.record(run, 0, "BASELINE", **failed)
        agent = Agent(
            cfg.model_copy(update=dict(target_root=root, publish=False)),
            provider,
            LocalPolicy(),
            runner,
            audit,
            out / "reports",
        )
        row = await agent.run(run, event)
        row.update(
            case=n,
            exception=exc,
            baseline_exit=failed["sandbox_exit_code"],
            equivalent=None,
            usd=None,
        )
        if live and not defer_judge:
            if row["state"] == "REPORTED":
                ref = case["source"].replace(case["old"], case["new"])
                patch = (out / "reports" / run / "change.diff").read_text()
                try:
                    row["equivalent"] = (
                        await judge(
                            provider,
                            audit,
                            run,
                            ref,
                            case["source"] + "\nApply this diff:\n" + patch,
                        )
                    ).equivalent
                except Exception as e:
                    row["judge_error"] = type(e).__name__
            events = [
                json.loads(s) for s in cfg.audit.read_text().splitlines() if run in s
            ]
            usage = [
                r for r in events if r["run_id"] == run and r["event"] == "response"
            ]
            if (
                usage
                and cfg.input_usd_per_million is not None
                and cfg.output_usd_per_million is not None
                and all(
                    r["prompt_tokens"] is not None
                    and r["completion_tokens"] is not None
                    for r in usage
                )
            ):
                row["usd"] = (
                    sum(
                        r["prompt_tokens"] * cfg.input_usd_per_million
                        + r["completion_tokens"] * cfg.output_usd_per_million
                        for r in usage
                    )
                    / 1e6
                )
        return row


async def main(args):
    cfg = Settings()
    if args.live and not (
        cfg.llm_provider != "replay" and cfg.llm_model_name and cfg.llm_base_url
    ):
        raise SystemExit(
            "Configure LLM_PROVIDER, LLM_MODEL_NAME and LLM_BASE_URL first"
        )
    out = Path("benchmarks/results") / ("live" if args.live else "replay")
    if args.limit != 50:
        out = out / "subset"
    out.mkdir(parents=True, exist_ok=True)
    runner = DockerRunner()
    rows = []
    for case in json.loads(Path("benchmarks/cases/suite.json").read_text())[
        : args.limit
    ]:
        row = await evaluate(case, cfg, runner, args.live, out)
        print(row, flush=True)
        rows.append(row)
    summary = summarize(rows, args.manual_mean_seconds)
    print(summary)
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    (out / "cases.json").write_text(json.dumps(rows, indent=2))
    with (out / "cases.csv").open("w") as f:
        w = csv.DictWriter(f, sorted(set().union(*(r.keys() for r in rows))))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--manual-mean-seconds", type=float)
    asyncio.run(main(p.parse_args()))
