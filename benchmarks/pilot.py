"""Exercise the real webhook with controlled upstream failure and OPA REST."""

import argparse
import asyncio
import hmac
import json
import os
import secrets
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from self_healing_agent.config import Settings
from self_healing_agent.guardrails.opa_evaluator import changes
from self_healing_agent.ingestion.webhook_router import build, create_app
from self_healing_agent.llm.client import ReplayClient

from .heldout import POOL, stage_case
from .real import CACHE, OUT, PILOT, DockerRunner, ids, sha, stage


def exercise(live, number=250, *, local=False, experiment=None, guided=None):
    if experiment:
        import re

        if not live or local or not re.fullmatch(r"[a-z0-9_-]{1,48}", experiment):
            raise ValueError("Use --live and a simple experiment name")
        dest = OUT.parent / "repository_reruns" / experiment
        if (dest / f"{number}.json").exists():
            raise FileExistsError("Use a new experiment name")
    else:
        dest = None
    live = live or local
    other = number != 250
    if other:
        row = next(r for r in POOL if r[1] == number)
        evidence = json.loads((OUT / f"{number}.json").read_text())
        if not evidence["ready"] or evidence["case"] != row:
            raise ValueError("invalid controls")
        records = evidence["records"]
        rev = row[2]
        hashes = evidence["archives"]
        revisions = row[2:4]
        logfile = OUT / f"{number}-False-True-0/pytest.log"
        path = row[4]

        def prepare(root, visible):
            return stage_case(root, row, False, visible)
    else:
        logfile = OUT / f"{PILOT[0][:8]}-True-0/pytest.log"
        path = "src/humanize/filesize.py"

        def prepare(root, visible):
            return stage(root, PILOT[0], visible)

        revisions = PILOT
        records = json.loads((OUT / "controls.json").read_text())
        rev = PILOT[0]
        hashes = [records[i]["archive"] for i in [0, 2]]
    if any(
        sha((CACHE / f"{s}.tar.gz").read_bytes()) != h
        for s, h in zip(revisions, hashes)
    ):
        raise ValueError("unverified archive")
    hint = None
    if guided:
        if dest is None:
            raise ValueError("Guidance requires isolated live experiment")
        note = json.loads(Path("benchmarks/real_cases/diagnostics.json").read_text())[
            str(number)
        ]
        if note["revision"] != rev:
            raise ValueError("Diagnostic revision mismatch")
        hint = (note["function"], note[guided])
    return run_case(
        live,
        number,
        prepare,
        records,
        rev,
        path,
        logfile,
        local=local,
        dest=dest,
        hint=hint,
    )


def run_case(
    live,
    number,
    prepare,
    records,
    rev,
    path,
    logfile,
    local=False,
    dest=None,
    hint=None,
):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        assert prepare(root, True) == records[-1]["test_hash"]
        log = logfile.read_text()
        secret = secrets.token_hex(32)
        cfg = Settings(
            _env_file=None,
            target_root=root,
            repository_mode=dest is not None,
            repository_focus=hint,
            expected_revision=rev,
            llm_provider="local" if live else "replay",
            llm_model_name="qwen3.5:9b-mlx"
            if local
            else "qwen4-35b-a3b"
            if live
            else "upstream-control",
            decoding="ollama" if local else "schema",
            llm_base_url="http://127.0.0.1:11434"
            if local
            else "http://localhost:1234/v1",
            llm_max_tokens=8192 if dest else 4096,
            llm_reasoning_effort="none" if dest else None,
            llm_timeout=42,
            llm_api_key="" if local else "lm-studio",
            webhook_secret=secret,
            opa_url=f"http://127.0.0.1:{int(os.getenv('PILOT_OPA_PORT', '18182'))}",
            publish=False,
        )
        agent = build(cfg)
        agent.reports = (dest or OUT) / "reports"
        if number != 250:
            agent.runner = DockerRunner(real=True)
        image_ids = {
            image["Id"]
            for image in agent.runner.client.api.images()
            if agent.runner.image in (image.get("RepoTags") or [])
        }
        if image_ids != {records[0]["image"]}:
            raise ValueError("image changed")
        if not live and number != 250:
            agent.provider = ReplayClient([])
            try:
                from self_healing_agent.diagnostics.exports import diagnose

                location = diagnose(log, root)
            except ValueError:
                pass
            else:
                print("Ready for live generation", number, location["path"])
                return
        if not live and number == 250:
            from self_healing_agent.diagnostics.exports import diagnose

            context = diagnose(log, root)
            agent.provider = ReplayClient(
                [
                    json.dumps(
                        dict(
                            diagnosis="Known upstream formatting repair for the offline transport control.",
                            root_cause_category="LOGIC_OR_BOUNDARY_REGRESSION",
                            ieee829_incident=dict(
                                incident_id="{incident_id}",
                                exception_type="AssertionError",
                                faulty_file_path=path,
                                faulty_line_number=context["line"],
                                severity="MEDIUM",
                            ),
                            target_file_path=path,
                            original_code_block='return f"{bytes_} Byte"',
                            patched_code_block='return f"{int(bytes_)} Byte"',
                            confidence_score=1.0,
                        )
                    )
                ]
            )
        with TestClient(create_app(cfg, lambda _: agent)) as client:

            def post(revision, sign=True):
                data = json.dumps(
                    dict(conclusion="failure", revision=revision, log=log)
                ).encode()
                sig = (
                    "sha256=" + hmac.digest(secret.encode(), data, "sha256").hex()
                    if sign
                    else ""
                )
                return client.post(
                    "/webhook/github",
                    content=data,
                    headers={"x-hub-signature-256": sig},
                )

            assert post(rev, False).status_code == 401
            assert post("0" * 40).status_code == 409
            response = post(rev)
            assert response.status_code == 202
            run = response.json()["run_id"]
            events = client.get("/events/" + run).text
        trace = [
            json.loads(line)
            for line in cfg.audit.read_text().splitlines()
            if run in line
        ]
        result = trace[-1]["outcome"]
        folder = agent.reports / run
        folder.mkdir(exist_ok=True, parents=True)
        (folder / "events.sse").write_text(events)
        passed = False
        if result["state"] == "REPORTED":
            dto = [r["validated_dto"] for r in trace if r["event"] == "validated"][-1]
            if path is None:
                from self_healing_agent.schemas.dto import source_path

                path = source_path(dto["target_file_path"])
            assert dto["target_file_path"] == path
            original = (root / path).read_text()
            from self_healing_agent.diagnostics.correctness import expand

            probes = [
                e["variant"]
                for e in trace
                if e["event"] == "EXPRESSION_TRIAL" and e["passed"]
            ]
            candidate = expand(
                original,
                dto["original_code_block"],
                dto["patched_code_block"],
                probes[-1] if probes else None,
            )
            diff = changes(path, original, candidate, dto["confidence_score"])[0]
            assert (
                sha(diff.encode())
                == result["patch_sha256"]
                == sha((folder / "change.diff").read_bytes())
            )
            with tempfile.TemporaryDirectory() as clean:
                clean_root = Path(clean).resolve()
                assert prepare(clean_root, False) == records[0]["test_hash"]
                checks = asyncio.run(
                    DockerRunner(evidence=folder, real=number != 250).run(
                        clean_root, path, candidate
                    )
                )
                passed = checks["passed"] and ids(folder) == [
                    tuple(i) for i in records[2]["tests"]
                ]
        result.update(case=number, independent=passed, recommend=live and passed)
        asyncio.run(agent.audit.record(run, result["k"], "INDEPENDENT", outcome=result))
        (folder / "decision.json").write_text(json.dumps(result, indent=2))
        if live:
            dest = dest or OUT.parent / ("local_pair" if local else "matched") / "real"
            dest.mkdir(parents=True, exist_ok=True)
            summary = dict(
                result,
                run_id=run,
                generator=cfg.llm_model_name,
                revision=rev,
                **(
                    dict(
                        guided=hint is not None,
                        max_tokens=cfg.llm_max_tokens,
                        reasoning_effort=cfg.llm_reasoning_effort,
                        budget_s=cfg.run_budget,
                    )
                    if cfg.repository_mode
                    else {}
                ),
            )
            (dest / f"{number}.json").write_text(json.dumps(summary, indent=2))
        print(result)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--local", action="store_true")
    mode.add_argument("--live", action="store_true")
    p.add_argument("--case", type=int, choices=[250, 329, 5703, 4670], default=250)
    p.add_argument("--experiment")
    p.add_argument("--guided", choices=["observation", "followup", "review"])
    opts = p.parse_args()
    exercise(
        opts.live,
        opts.case,
        local=opts.local,
        experiment=opts.experiment,
        guided=opts.guided,
    )
