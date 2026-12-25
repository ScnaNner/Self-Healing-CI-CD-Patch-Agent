"""Generate with local Ollama and separately judge verified synthetic cases with Gemini."""

import argparse
import asyncio
import csv
import getpass
import hashlib
import json
import sys
import warnings
from pathlib import Path

import httpx
from pydantic import SecretStr

from self_healing_agent.config import Settings
from self_healing_agent.llm.client import ChatClient
from self_healing_agent.sandbox.docker_runner import DockerRunner
from self_healing_agent.telemetry.prompt_logger import PromptAuditLogger
from self_healing_agent.telemetry.space_metrics import summarize

from .llm_judge import judge
from .run_benchmarks import evaluate

MODEL = "qwen3.5:9b-mlx"
JUDGE = "gemini-3.1-flash-lite"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"
ROOT = Path("benchmarks/results/hybrid")
SUITE = Path("benchmarks/cases/suite.json")


def read_key():
    if not sys.stdin.isatty():
        raise SystemExit("Run the judge in an interactive Terminal.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Gemini API key (hidden, this session only): ").strip()
    if not key:
        raise SystemExit("No key supplied.")
    return SecretStr(key)


def save(out, rows):
    def write(name, obj):
        tmp = out / (name + ".tmp")
        tmp.write_text(json.dumps(obj, indent=2))
        tmp.replace(out / name)

    write("cases.json", rows)
    write("summary.json", summarize(rows))
    with (out / "cases.csv").open("w") as f:
        writer = csv.DictWriter(f, sorted(set().union(*(r.keys() for r in rows))))
        writer.writeheader()
        writer.writerows(rows)


async def generate(args, out, cases, rows):
    cfg = Settings(
        _env_file=None,
        llm_provider="local",
        llm_model_name=MODEL,
        llm_base_url="http://127.0.0.1:11434",
        llm_api_key=SecretStr(""),
        decoding="ollama",
        publish=False,
    )
    runner = DockerRunner()
    for case in cases:
        if any(row["case"] == case["id"] for row in rows):
            continue
        row = await evaluate(case, cfg, runner, True, out, defer_judge=True)
        row["generator"] = MODEL
        rows.append(row)
        save(out, rows)
        print(row, flush=True)


async def score(out, cases, rows, interval, model, *, key=None, checkpoint=True):
    pending = [r for r in rows if r["state"] == "REPORTED" and r["equivalent"] is None]
    if not pending:
        print("No verified cases awaiting judgment.")
        return
    if any(r.get("judge_model", model) != model for r in rows):
        raise SystemExit("Resume with the original judge model.")
    cfg = Settings(
        _env_file=None,
        llm_provider="api",
        llm_base_url=GEMINI,
        llm_model_name=model,
        decoding="schema",
        llm_api_key=key or read_key(),
        publish=False,
    )
    client = ChatClient(cfg)
    audit = PromptAuditLogger(cfg.audit, model)
    for i, row in enumerate(pending):
        case = cases[row["case"] - 1]
        run = row["run_id"]
        path = out / "reports" / run / "change.diff"
        if not path.resolve().is_relative_to((out / "reports").resolve()):
            raise ValueError("invalid report path")
        patch = path.read_bytes()
        if hashlib.sha256(patch).hexdigest() != row["patch_sha256"]:
            raise ValueError("diff changed since verification")
        if i:
            await asyncio.sleep(interval)
        try:
            verdict = await judge(
                client,
                audit,
                run,
                case["source"].replace(case["old"], case["new"]),
                case["source"] + "\nApply this diff:\n" + patch.decode(),
            )
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 429:
                raise SystemExit(
                    "Gemini quota reached. Resume later with the same command."
                ) from None
            raise SystemExit(
                f"Gemini HTTP {status}. Check the model and key. Progress saved."
            ) from None
        except Exception as exc:
            raise SystemExit(
                f"Judge stopped ({type(exc).__name__}). Progress saved."
            ) from None
        row.update(equivalent=verdict.equivalent, judge_model=model)
        if checkpoint:
            save(out, rows)
        print(f"Case {row['case']} equivalent={verdict.equivalent}")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["generate", "judge"])
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--judge-model", default=JUDGE)
    args = parser.parse_args()
    if not 1 <= args.limit <= 50 or args.interval < 1:
        parser.error("Use 1–50 cases and at least 1 second between calls.")
    out = ROOT / f"n{args.limit}"
    out.mkdir(exist_ok=True, parents=True)
    cases = json.loads(SUITE.read_text())[: args.limit]
    index = out / "cases.json"
    rows = json.loads(index.read_text()) if index.exists() else []
    if args.phase == "generate":
        await generate(args, out, cases, rows)
    else:
        await score(out, cases, rows, args.interval, args.judge_model)


if __name__ == "__main__":
    asyncio.run(main())
