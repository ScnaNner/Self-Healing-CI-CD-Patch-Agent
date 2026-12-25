import asyncio
import json
import time
import uuid

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from self_healing_agent.config import Settings
from self_healing_agent.guardrails.opa_evaluator import OPA
from self_healing_agent.llm.client import provider_for
from self_healing_agent.llm.orchestrator import Agent
from self_healing_agent.sandbox.docker_runner import DockerRunner
from self_healing_agent.schemas.dto import Failure
from self_healing_agent.telemetry.prompt_logger import PromptAuditLogger

from .hmac_verifier import verify


def build(cfg):
    return Agent(
        cfg,
        provider_for(cfg),
        OPA(cfg.opa_url),
        DockerRunner(),
        PromptAuditLogger(
            cfg.audit, cfg.llm_model_name if cfg.llm_provider != "replay" else None
        ),
    )


def create_app(cfg=None, factory=build):
    api = FastAPI(title="CI repair")
    cfg = cfg or Settings()
    runs = {}

    @api.post("/webhook/github", status_code=202)
    @api.post("/webhook/jenkins", status_code=202)
    async def ingest(req: Request, tasks: BackgroundTasks):
        raw = bytearray()
        async for part in req.stream():
            if len(raw) + len(part) > 200000:
                raise HTTPException(413)
            raw.extend(part)
        if not verify(
            cfg.webhook_secret.get_secret_value(),
            raw,
            req.headers.get("x-hub-signature-256", ""),
        ):
            raise HTTPException(401)
        try:
            failure = Failure.model_validate_json(bytes(raw))
        except ValidationError:
            raise HTTPException(422, "Expected signed failure envelope")
        if cfg.expected_revision and cfg.expected_revision != failure.revision:
            raise HTTPException(409, "Revision mismatch")
        if cfg.llm_provider != "replay" and (
            not cfg.llm_model_name or not cfg.llm_base_url
        ):
            raise HTTPException(
                503, "Configure a live provider or use the offline replay"
            )
        run = uuid.uuid4().hex
        try:
            agent = factory(cfg)
        except Exception:
            raise HTTPException(503, "Runner unavailable")
        runs[run] = time.monotonic()
        if len(runs) > 500:
            runs.pop(next(iter(runs)))
        tasks.add_task(agent.run, run, failure)
        return {"run_id": run}

    @api.get("/events/{run}")
    async def events(run: str):
        if run not in runs:
            raise HTTPException(404)

        async def stream():
            offset = 0
            while True:
                if cfg.audit.exists():
                    with cfg.audit.open() as f:
                        f.seek(offset)
                        for line in f:
                            if not line.endswith("\n"):
                                break
                            offset += len(line.encode())
                            if run not in line:
                                continue
                            row = json.loads(line)
                            if row["run_id"] != run:
                                continue
                            public = {
                                k: row[k]
                                for k in (
                                    "timestamp",
                                    "event",
                                    "iteration_k",
                                    "opa_result",
                                    "patch_sha256",
                                )
                                if k in row
                            }
                            yield "data: " + json.dumps(public) + "\n\n"
                            if "outcome" in row:
                                return
                if time.monotonic() - runs.get(run, 0) > cfg.run_budget + 6:
                    return
                await asyncio.sleep(0.2)

        return StreamingResponse(stream(), media_type="text/event-stream")

    return api


app = create_app()
