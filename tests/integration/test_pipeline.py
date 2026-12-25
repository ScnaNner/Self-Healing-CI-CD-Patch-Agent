import asyncio
import base64
import hmac
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from benchmarks.cases.build import generate
from benchmarks.llm_judge import judge
from benchmarks.run_benchmarks import replay
from self_healing_agent.config import Settings
from self_healing_agent.delivery.pr_dispatcher import dispatch
from self_healing_agent.ingestion.webhook_router import create_app
from self_healing_agent.llm.client import ChatClient, ReplayClient
from self_healing_agent.llm.orchestrator import Agent
from self_healing_agent.llm.prompt_registry import render
from self_healing_agent.sandbox.docker_runner import DockerRunner, metrics, stage
from self_healing_agent.schemas.dto import CandidateCodePatchDTO, Failure, Verdict
from self_healing_agent.telemetry.prompt_logger import PromptAuditLogger
from self_healing_agent.telemetry.space_metrics import summarize

REV = "a" * 40
EVENT = Failure(
    conclusion="failure",
    log="src/task.py:2: in repair\nAttributeError: lowercase",
    revision=REV,
)
CASE = generate()[1]


def patch(**updates):
    raw = next(replay(CASE, "run", "AttributeError", 2).outputs)
    return json.dumps(json.loads(raw) | updates)


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/task.py").write_text(CASE["source"])
    return Settings(
        _env_file=None,
        target_root=tmp_path,
        webhook_secret="example",
        llm_provider="local",
        llm_model_name="local",
        llm_base_url="http://localhost:8001/v1",
        audit=tmp_path / "audit",
        publish=False,
    )


def make(cfg, outputs):
    runner = AsyncMock()
    runner.run.return_value = metrics("<suite><testcase/></suite>", 0)
    policy = AsyncMock()
    policy.allow.return_value = True
    return Agent(
        cfg,
        ReplayClient(outputs),
        policy,
        runner,
        PromptAuditLogger(cfg.audit),
        cfg.target_root / "reports",
    )


async def test_retry(cfg):
    agent = make(cfg, ["{}", patch(patched_code_block="invalid syntax"), patch()])
    row = await agent.run("run", EVENT)
    assert row["k"] == 3 and row["state"] == "REPORTED"
    assert (
        agent.runner.run.await_args.args[-1] == "def repair(x):\n    return x.lower()\n"
    )
    assert (agent.reports / "run" / "report.json").is_file()
    assert "ast_violations" in cfg.audit.read_text()
    assert (cfg.target_root / "src/task.py").read_text() == CASE["source"]
    assert summarize([row], 60)["pass1"] == 0


async def test_denials(cfg):
    agent = make(
        cfg,
        [
            patch(target_file_path="app/y.py"),
            patch(original_code_block="unrelated"),
            patch(),
        ],
    )
    agent.policy.allow.return_value = False
    assert (await agent.run("run", EVENT))["state"] == "ESCALATED"
    agent.runner.run.assert_not_called()
    agent = make(cfg, [patch()] * 3)
    agent.runner.run.return_value = metrics("<x/>", 0)
    assert (await agent.run("run", EVENT))["state"] == "ESCALATED"
    assert agent.runner.run.await_count == 1
    assert "DUPLICATE" in cfg.audit.read_text()
    cfg.deadline = 0.01

    async def slow(*a):
        await asyncio.sleep(0.1)

    agent.provider.complete = slow
    assert (await agent.run("run", EVENT))["error"] == "TimeoutError"


def test_signed_webhook(cfg):
    class Dynamic:
        mode = "replay"

        async def complete(self, prompt, schema):
            return patch().replace(
                "TIR-run",
                json.loads(prompt["rendered_user_prompt"])["context"]["incident_id"],
            ), {}

    def factory(c):
        agent = make(c, [])
        agent.provider = Dynamic()
        return agent

    client = TestClient(create_app(cfg, factory))
    raw = EVENT.model_dump_json().encode()

    def send(raw, path="github"):
        signature = hmac.digest(b"example", raw, "sha256").hex()
        return client.post(
            "/webhook/" + path,
            content=raw,
            headers={"x-hub-signature-256": "sha256=" + signature},
        )

    assert client.post("/webhook/github", content=raw).status_code == 401
    assert send(b"bad").status_code == 422
    assert send(b"a" * 200001).status_code == 413
    assert client.get("/events/none").status_code == 404
    for path in ["github", "jenkins"]:
        r = send(raw, path)
        assert r.status_code == 202
        text = client.get("/events/" + r.json()["run_id"]).text
        assert "REPORTED" in text and "rendered_system_prompt" not in text
    cfg.llm_model_name = ""
    assert send(raw).status_code == 503


async def test_client_and_judge(cfg, monkeypatch):
    async def post(self, url, *, json, headers):
        assert url.endswith("/v1/chat/completions") and json["model"] == "local"
        assert ("grammar" in json) == (cfg.decoding == "gbnf")
        assert json.get("max_tokens") == cfg.llm_max_tokens
        assert json.get("reasoning_effort") == cfg.llm_reasoning_effort
        content = '{"equivalent":true,"explanation":"same return values"}'
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 3},
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    c = ChatClient(cfg)
    for mode in ["schema", "gbnf"]:
        cfg.llm_max_tokens = 4096 if mode == "schema" else None
        cfg.llm_reasoning_effort = "none" if mode == "schema" else None
        cfg.decoding = mode
        answer = await judge(
            c, PromptAuditLogger(cfg.audit, "local"), "judge", "a", "a"
        )
        assert answer.equivalent
        await c.complete(
            render({"exception": "ImportError"}, {}), CandidateCodePatchDTO
        )
    cfg.llm_base_url = "http://external.example"
    with pytest.raises(ValueError):
        await c.complete({}, Verdict)


async def test_review(cfg, monkeypatch):
    calls = []

    async def fake(self, method, url, **kwargs):
        calls.append((method, url, kwargs))
        return httpx.Response(
            200,
            json={
                "sha": REV,
                "content": base64.b64encode(b"old").decode(),
                "html_url": "draft",
            },
            request=httpx.Request(method, "https://example.org"),
        )

    monkeypatch.setattr(httpx.AsyncClient, "request", fake)
    args = (cfg, "abc", REV, "src/x.py", "old", "new", "report")
    with pytest.raises(ValueError):
        await dispatch(*args)
    cfg.publish = True
    cfg.github_repo = "org/project"
    cfg.github_token = type(cfg.github_token)("dummy")
    assert await dispatch(*args) == "draft"
    assert (
        calls[-1][2]["json"]["draft"]
        and calls[-1][2]["json"]["head"] == "fix/self-heal-abc"
    )
    with pytest.raises(ValueError):
        await dispatch(cfg, "abc", REV, "src/x.py", "wrong", "new", "report")


async def test_docker(cfg):
    client = MagicMock()
    box = MagicMock()
    box.wait.return_value = {"StatusCode": 1}
    box.logs.return_value = b"failed"

    def launch(image, **kwargs):
        assert (
            kwargs["network_mode"] == "none"
            and kwargs["cap_drop"] == ["ALL"]
            and kwargs["read_only"]
        )
        output = next(
            Path(p) for p, v in kwargs["volumes"].items() if v["mode"] == "rw"
        )
        (output / "report.xml").write_text(
            "<suite><testcase><failure/></testcase></suite>"
        )
        return box

    client.containers.run.side_effect = launch
    result = await DockerRunner(client).run(cfg.target_root, "src/task.py", "pass")
    assert not result["passed"] and result["feedback"] == "failed"
    box.remove.assert_called_once()
    (cfg.target_root / "src/link.py").symlink_to("task.py")
    with pytest.raises(ValueError):
        stage(cfg.target_root, cfg.target_root / "out")


def test_dashboard(cfg, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("AUDIT", str(cfg.audit))
    cfg.audit.write_text(
        json.dumps(
            dict(
                run_id="sample",
                model=None,
                event="request",
                iteration_k=1,
                timestamp="2026-01-01T00:00:00+00:00",
            )
        )
        + "\n"
    )
    page = AppTest.from_file(
        str(Path("src/self_healing_agent/ui/streamlit_app.py").resolve())
    ).run(timeout=15)
    assert not page.exception
    assert len(page.tabs) == 4


async def test_provider_selection(cfg, monkeypatch):
    from self_healing_agent.llm.client import provider_for

    cfg.llm_provider = "replay"
    p = provider_for(cfg)
    response, _ = await p.complete(
        render({"incident_id": "TIR-x", "exception": "AttributeError"}, {}),
        CandidateCodePatchDTO,
    )
    assert (
        CandidateCodePatchDTO.model_validate_json(response).ieee829_incident.incident_id
        == "TIR-x"
    )
    cfg.llm_provider = "api"
    with pytest.raises(ValueError):
        await provider_for(cfg).complete({}, Verdict)


async def test_budget_stop(cfg):
    agent = make(cfg, [])
    agent.provider.mode = "live"
    cfg.deadline = 4
    result = await agent.run("budget", EVENT)
    assert result["k"] == 0 and result["state"] == "ESCALATED"
    assert "BUDGET_STOP" in cfg.audit.read_text()
