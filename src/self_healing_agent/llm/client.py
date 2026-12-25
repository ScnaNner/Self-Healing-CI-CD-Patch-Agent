import json
import time
from pathlib import Path
from typing import Protocol

import httpx

from self_healing_agent.schemas.dto import Verdict


class LLMProviderProtocol(Protocol):
    mode: str

    async def complete(self, prompt, schema) -> tuple[str, dict]: ...


class ChatClient:
    mode = "live"

    def __init__(self, cfg):
        self.cfg = cfg

    async def complete(self, prompt, schema):
        c = self.cfg
        url = httpx.URL(c.llm_base_url)
        local = url.host in {"localhost", "127.0.0.1", "::1"}
        if not c.llm_model_name or not (
            (c.llm_provider == "local" and local and url.scheme in {"http", "https"})
            or (c.llm_provider == "api" and url.scheme == "https")
        ):
            raise ValueError("missing live configuration")
        data = dict(
            model=c.llm_model_name,
            messages=[
                dict(role=role, content=prompt[f"rendered_{role}_prompt"])
                for role in ("system", "user")
            ],
        )
        if c.decoding == "ollama":
            if c.llm_provider != "local":
                raise ValueError("Ollama requires a loopback provider")
            offline = c.repository_mode and not c.repository_focus
            data.update(
                format=schema.model_json_schema(),
                stream=False,
                think=False,
                options=dict(
                    temperature=0,
                    num_ctx=8192 if offline else 4096,
                    num_predict=(256 if schema.__name__ == "Review" else 600)
                    if offline
                    else 600,
                ),
            )
            async with httpx.AsyncClient(
                timeout=110 if offline else 42, trust_env=False
            ) as client:
                response = await client.post(
                    c.llm_base_url.rstrip("/") + "/api/chat", json=data
                )
                response.raise_for_status()
                body = response.json()
                if body.get("model") != c.llm_model_name:
                    raise ValueError("unexpected model")
                return body["message"]["content"], dict(
                    prompt_tokens=body.get("prompt_eval_count"),
                    completion_tokens=body.get("eval_count"),
                )
        if c.decoding == "gbnf":
            file = "verdict" if schema is Verdict else "candidate_patch_dto"
            data["grammar"] = Path(f"grammars/{file}.gbnf").read_text()
        else:
            data["response_format"] = dict(
                type="json_schema",
                json_schema=dict(
                    name=schema.__name__, strict=True, schema=schema.model_json_schema()
                ),
            )
        if c.llm_reasoning_effort is not None:
            data["reasoning_effort"] = c.llm_reasoning_effort
        if c.llm_max_tokens is not None:
            data["max_tokens"] = c.llm_max_tokens
        async with httpx.AsyncClient(
            timeout=180 if c.repository_mode else c.llm_timeout, trust_env=False
        ) as client:
            r = await client.post(
                c.llm_base_url.rstrip("/") + "/chat/completions",
                json=data,
                headers={"Authorization": "Bearer " + c.llm_api_key.get_secret_value()}
                if c.llm_api_key.get_secret_value()
                else {},
            )
            r.raise_for_status()
            body = r.json()
            if body.get("model", c.llm_model_name) != c.llm_model_name:
                raise ValueError("unexpected model")
            return body["choices"][0]["message"]["content"], body.get("usage", {})


class ReplayClient:
    mode = "replay"

    def __init__(self, outputs):
        self.outputs = iter(outputs)

    async def complete(self, prompt, schema):
        output = next(self.outputs)
        if "{incident_id}" in output:
            context = json.loads(prompt["rendered_user_prompt"])["context"]
            output = output.replace("{incident_id}", context["incident_id"])
        return output, {}


def provider_for(cfg):
    if cfg.llm_provider == "replay":
        return ReplayClient(Path("prompts/replay.jsonl").read_text().splitlines())
    return ChatClient(cfg)


async def request(provider, audit, run, k, prompt, schema, *, convert=None):
    await audit.record(
        run, k, "request", mode=provider.mode, contract=schema.__name__, **prompt
    )
    start = time.monotonic()
    try:
        raw, usage = await provider.complete(prompt, schema)
    except BaseException as e:
        await audit.record(
            run,
            k,
            "provider_error",
            error=type(e).__name__,
            latency_ms=(time.monotonic() - start) * 1000,
        )
        raise
    await audit.record(
        run,
        k,
        "response",
        mode=provider.mode,
        raw_llm_output=raw,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
        latency_ms=(time.monotonic() - start) * 1000,
    )
    dto = schema.model_validate_json(raw)
    if convert:
        dto = convert(dto)
    await audit.record(run, k, "validated", validated_dto=dto.model_dump())
    return dto
