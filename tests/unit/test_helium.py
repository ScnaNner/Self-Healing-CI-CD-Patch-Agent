import json

import httpx
import pytest

from benchmarks.helium import Helium, select_model
from benchmarks.llm_judge import judge
from self_healing_agent.telemetry.prompt_logger import PromptAuditLogger


async def test_helium_discovery_and_resume():
    def models(request):
        if "pageToken" not in request.url.params:
            return httpx.Response(200, json={"nextPageToken": "next"})
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/" + name,
                        "supportedGenerationMethods": ["generateContent"],
                    }
                    for name in (
                        "gemini-helium",
                        "gemini-4-helium",
                        "gemini-3.1-flash-lite",
                    )
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(models)) as client:
        assert await select_model(client, {}) == "gemini-4-helium"
        assert (
            await select_model(client, {"x": {"judge_model": "gemini-helium"}})
            == "gemini-helium"
        )
        with pytest.raises(RuntimeError):
            await select_model(client, {"x": {"judge_model": "gemini-3.1-flash-lite"}})


async def test_helium_judgment_audit(tmp_path):
    name = "gemini-4-helium"

    def respond(request):
        assert request.url.path.endswith(name + ":generateContent")
        body = json.loads(request.content)
        assert body["generationConfig"]["responseMimeType"] == "application/json"
        assert json.loads(body["contents"][0]["parts"][0]["text"]) == {
            "reference": "A",
            "candidate": "B",
        }
        return httpx.Response(
            200,
            json={
                "modelVersion": name,
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "ignored"},
                                {
                                    "text": json.dumps(
                                        {
                                            "equivalent": False,
                                            "explanation": "Different outputs.",
                                        }
                                    )
                                },
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 8},
            },
        )

    path = tmp_path / "audit.jsonl"
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        verdict = await judge(
            Helium(client, name), PromptAuditLogger(path, name), "mock", "A", "B"
        )
    assert verdict.equivalent is False
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [r["event"] for r in rows] == ["request", "response", "validated"]
    assert rows[1]["prompt_tokens"] == 20 and rows[1]["completion_tokens"] == 8
    assert "ignored" not in path.read_text()
