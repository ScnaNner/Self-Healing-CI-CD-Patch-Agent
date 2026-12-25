"""Judge the saved Qwen4 cohort with Gemini Helium, resuming by run ID."""

import argparse
import asyncio
import fcntl
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from pydantic import ValidationError

from scripts.live_evidence import analyze, load
from self_healing_agent.config import Settings
from self_healing_agent.telemetry.prompt_logger import PromptAuditLogger

from .hybrid import read_key
from .llm_judge import judge

ROOT = Path("benchmarks/results/colab/1797794049669525000")
CHECKPOINT = ROOT / "judgments.json"
API = "https://generativelanguage.googleapis.com/v1beta"
MODELS = ("gemini-4-helium", "gemini-helium")


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2))
    temp.replace(path)


def status(message):
    print(message, flush=True)
    save(ROOT / "judge_status.json", {"status": message})


async def select_model(client, saved):
    available = set()
    params = {"pageSize": 100}
    while True:
        result = await client.get(API + "/models", params=params)
        result.raise_for_status()
        page = result.json()
        for item in page.get("models", []):
            if "generateContent" in item.get("supportedGenerationMethods", []):
                available.add(item["name"].removeprefix("models/"))
        if not page.get("nextPageToken"):
            break
        params["pageToken"] = page["nextPageToken"]
    for name in MODELS:
        if name in available and all(v["judge_model"] == name for v in saved.values()):
            return name
    raise RuntimeError("No matching Helium model available")


class Helium:
    mode = "live"

    def __init__(self, client, model):
        self.client, self.model = client, model

    async def complete(self, prompt, schema):
        body = {
            "systemInstruction": {
                "parts": [{"text": prompt["rendered_system_prompt"]}]
            },
            "contents": [
                {"role": "user", "parts": [{"text": prompt["rendered_user_prompt"]}]}
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema.model_json_schema(),
            },
        }
        r = await self.client.post(
            f"{API}/models/{self.model}:generateContent", json=body
        )
        r.raise_for_status()
        data = r.json()
        version = data.get("modelVersion", self.model)
        if "helium" not in version.lower():
            raise ValueError("Unexpected model")
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        usage = data.get("usageMetadata", {})
        return text, dict(
            prompt_tokens=usage.get("promptTokenCount"),
            completion_tokens=usage.get("candidatesTokenCount"),
        )


def export():
    metrics, _ = analyze(root=ROOT, generator="qwen4-35b-a3b")
    summary = load(ROOT / "summary.json")
    summary.update(
        judged=metrics["judged"],
        equivalent=metrics["equivalent"],
        judge_rate=metrics["judge_rate"],
        judge_model=next(iter(load(CHECKPOINT).values()))["judge_model"],
        judge_prompt="judge-2",
    )
    save(ROOT / "summary.json", summary)
    return metrics


async def wait_until_reset():
    zone = ZoneInfo("America/Los_Angeles")
    reset = (datetime.now(zone) + timedelta(days=1)).replace(
        hour=0, minute=1, second=0, microsecond=0
    )
    status(
        f"Waiting until {reset.astimezone().isoformat()} for quota reset. Leave Terminal open."
    )
    while (seconds := reset.timestamp() - datetime.now().timestamp()) > 0:
        await asyncio.sleep(min(60, seconds))


async def main(after_reset=False):
    sources = {}
    metrics, _ = analyze(
        final=False, sources=sources, root=ROOT, generator="qwen4-35b-a3b"
    )
    assert metrics["n"] == 50 and metrics["passed"] > 0
    rows = [r for r in load(ROOT / "cases.json") if r["state"] == "REPORTED"]
    total = len(rows)
    assert len(sources) == total == metrics["passed"]
    saved = load(CHECKPOINT) if CHECKPOINT.exists() else {}
    assert saved.keys() <= {r["run_id"] for r in rows}
    if len(saved) == total:
        export()
        status("All eligible verdicts already saved.")
        return
    status(
        f"Qwen4 | Gemini Helium | full source v2 | {len(saved)}/{total} complete. Waiting for hidden key entry."
    )
    async with httpx.AsyncClient(timeout=44, trust_env=False) as client:
        while True:
            key = read_key().get_secret_value()
            if not key.isascii() or not key.isprintable() or " " in key:
                status("Unexpected characters. Enter only the Gemini key.")
                continue
            client.headers["x-goog-api-key"] = key
            status("Checking Helium availability")
            try:
                model = await select_model(client, saved)
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (400, 401, 403):
                    raise
                reason = (
                    "Invalid API key"
                    if "API_KEY_INVALID" in exc.response.text
                    else f"Model discovery HTTP {exc.response.status_code}"
                )
                status(reason + ". Re-enter your Gemini key or press Ctrl-C to stop.")
        if after_reset:
            await wait_until_reset()
        status(f"Using {model} for {total - len(saved)} pending cases")
        provider = Helium(client, model)
        audit = PromptAuditLogger(Settings(_env_file=None).audit, model)
        for row in rows:
            run = row["run_id"]
            if run in saved:
                continue
            for attempt in range(4):
                try:
                    verdict = await judge(
                        provider,
                        audit,
                        run + "-judge2",
                        *sources[run],
                        full_source=True,
                    )
                    break
                except (httpx.HTTPError, ValidationError) as exc:
                    delay = 10
                    if isinstance(exc, httpx.HTTPStatusError):
                        code = exc.response.status_code
                        if code == 429:
                            if "perday" in exc.response.text.lower():
                                status("Daily quota reached. Resume after reset.")
                                return
                            delay = 65
                        elif code < 500:
                            raise
                    if attempt == 3:
                        raise
                    status(
                        f"Case {row['case']} retry in {delay}s ({type(exc).__name__})"
                    )
                    await asyncio.sleep(delay)
            saved[run] = dict(judge_model=model, equivalent=verdict.equivalent)
            save(CHECKPOINT, saved)
            export()
            status(
                f"{model} {len(saved)}/{total} saved. Case {row['case']} equivalent={verdict.equivalent}"
            )
            if len(saved) < total:
                await asyncio.sleep(7)
    metrics = export()
    status(f"Completed. {metrics['equivalent']}/{total} equivalent.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--after-reset", action="store_true")
    parser.add_argument(
        "--cohort", choices=["historical", "v1", "v2"], default="historical"
    )
    args = parser.parse_args()
    if args.cohort != "historical":
        ROOT = Path("benchmarks/results/matched") / args.cohort
        CHECKPOINT = ROOT / "judgments.json"
    with (ROOT / "cases.json").open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            asyncio.run(main(args.after_reset))
        except httpx.HTTPStatusError as exc:
            status(f"Stopped. Gemini HTTP {exc.response.status_code}. Progress saved.")
        except Exception as exc:
            status(f"Stopped. {type(exc).__name__}. Progress saved.")
