import hashlib
import json

import httpx
import pytest
from pydantic import SecretStr

from benchmarks import hybrid
from self_healing_agent.config import Settings
from self_healing_agent.llm.client import ChatClient
from self_healing_agent.schemas.dto import CandidateCodePatchDTO


async def test_local_no_credentials(monkeypatch):
    async def fake(self, url, *, json):
        assert url == "http://127.0.0.1:11434/api/chat"
        assert json["think"] is False
        assert json["format"]["title"] == "CandidateCodePatchDTO"
        assert json["options"]["num_ctx"] == 4096
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "model": hybrid.MODEL,
                "message": {"content": "{}"},
                "eval_count": 83,
                "prompt_eval_count": 42,
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake)
    cfg = Settings(
        _env_file=None,
        llm_provider="local",
        llm_model_name=hybrid.MODEL,
        llm_base_url="http://127.0.0.1:11434",
        decoding="ollama",
    )
    raw, usage = await ChatClient(cfg).complete(
        {"rendered_system_prompt": "system", "rendered_user_prompt": "user"},
        CandidateCodePatchDTO,
    )
    assert raw == "{}" and usage == dict(prompt_tokens=42, completion_tokens=83)
    cfg.llm_provider = "api"
    cfg.llm_base_url = "https://example.org"
    with pytest.raises(ValueError):
        await ChatClient(cfg).complete(
            {"rendered_system_prompt": "a", "rendered_user_prompt": "b"},
            CandidateCodePatchDTO,
        )


def test_terminal_only(monkeypatch):
    monkeypatch.setattr(hybrid.sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive"):
        hybrid.read_key()


async def test_quota_resume_and_no_key_in_log(tmp_path, monkeypatch):
    audit = tmp_path / "audit.jsonl"
    monkeypatch.setenv("AUDIT", str(audit))
    monkeypatch.setattr(hybrid, "read_key", lambda: SecretStr("dummy-private"))
    statuses = iter([429, 200])

    async def fake(self, url, *, json, headers):
        assert url == hybrid.GEMINI + "/chat/completions"
        assert headers == {"Authorization": "Bearer dummy-private"}
        return httpx.Response(
            next(statuses),
            request=httpx.Request("POST", url),
            json={
                "model": hybrid.JUDGE,
                "choices": [
                    {
                        "message": {
                            "content": '{"equivalent":true,"explanation":"same outputs"}'
                        }
                    }
                ],
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake)
    folder = tmp_path / "reports" / "abc"
    folder.mkdir(parents=True)
    (folder / "change.diff").write_bytes(b"diff")
    cases = json.loads(hybrid.SUITE.read_text())[:1]
    rows = [
        dict(
            run_id="abc",
            case=1,
            state="REPORTED",
            equivalent=None,
            patch_sha256=hashlib.sha256(b"diff").hexdigest(),
            k=1,
            seconds=1,
            valid=1,
            responses=1,
        )
    ]
    args = (tmp_path, cases, rows, 1, hybrid.JUDGE)
    with pytest.raises(SystemExit, match="quota"):
        await hybrid.score(*args)
    assert rows[0]["equivalent"] is None
    await hybrid.score(*args)
    assert rows[0]["equivalent"] is True
    await hybrid.score(*args)
    assert "dummy-private" not in audit.read_text()
    assert json.loads((tmp_path / "summary.json").read_text())["judge_rate"] == 1


async def test_watch_checkpoints(tmp_path, monkeypatch):
    from benchmarks import watch_judge as watcher

    folder = tmp_path / "n50"
    folder.mkdir()
    records = [
        dict(
            run_id=str(i),
            state="REPORTED" if i < 2 else "ESCALATED",
            case=i + 1,
            seconds=1.0,
            k=1,
            responses=1,
            valid=1,
            equivalent=None,
        )
        for i in range(50)
    ]
    (folder / "cases.json").write_text(json.dumps(records))
    (folder / "judgments.json").write_text(
        json.dumps({"0": dict(equivalent=True, judge_model=watcher.JUDGE)})
    )

    async def fast(_):
        pass

    async def mock(out, cases, rows, interval, model, *, key, checkpoint):
        assert not checkpoint and rows[0]["case"] == 2
        rows[0].update(equivalent=False, judge_model=model)

    monkeypatch.setattr(watcher, "ROOT", tmp_path)
    monkeypatch.setattr(watcher, "read_key", lambda: SecretStr("testing"))
    monkeypatch.setattr(watcher, "score", mock)
    monkeypatch.setattr(watcher.asyncio, "sleep", fast)
    await watcher.watch()
    assert json.loads((folder / "summary.json").read_text())["judge_rate"] == 0.5
    assert len(json.loads((folder / "judgments.json").read_text())) == 2
