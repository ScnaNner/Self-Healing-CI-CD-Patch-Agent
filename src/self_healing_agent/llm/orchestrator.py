import ast
import asyncio
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from pydantic import ValidationError

from self_healing_agent.config import Settings
from self_healing_agent.delivery.ieee829_generator import digest, report
from self_healing_agent.delivery.pr_dispatcher import dispatch
from self_healing_agent.diagnostics.ast_slicer import slice_context
from self_healing_agent.diagnostics.correctness import (
    expand,
    neighborhood,
    reproducer,
    search,
)
from self_healing_agent.diagnostics.exports import diagnose
from self_healing_agent.diagnostics.origin import resolve
from self_healing_agent.diagnostics.repository import focus, locate, visible_example
from self_healing_agent.diagnostics.runtime_trace import refine
from self_healing_agent.guardrails.ast_security_filter import inspect_source
from self_healing_agent.guardrails.opa_evaluator import OPA, changes
from self_healing_agent.sandbox.docker_runner import SandboxRunnerProtocol
from self_healing_agent.schemas.dto import CandidateCodePatchDTO, Failure
from self_healing_agent.telemetry.prompt_logger import PromptAuditLogger

from .client import LLMProviderProtocol, request
from .local_edit import Edit, Review, bind, local_prompt, remember
from .prompt_registry import render


def apply(dto, context, code):
    i = dto.ieee829_incident
    if (
        dto.target_file_path,
        i.faulty_file_path,
        i.faulty_line_number,
        i.exception_type,
        i.incident_id,
    ) != (
        context["path"],
        context["path"],
        context["line"],
        context["exception"],
        context["incident_id"],
    ):
        raise ValueError("incident mismatch")
    old = dto.original_code_block
    if old not in context["scope"] or code.count(old) != 1:
        raise ValueError("ambiguous or out-of-scope edit")
    return expand(code, old, dto.patched_code_block, context.get("verified_edit"))


@dataclass
class Agent:
    cfg: Settings
    provider: LLMProviderProtocol
    policy: OPA
    runner: SandboxRunnerProtocol
    audit: PromptAuditLogger
    reports: Path = Path("docs/prompt_logs/private")

    async def run(self, run, event: Failure):
        start = time.monotonic()
        k = 0
        state = "ESCALATED"
        result = dict(run_id=run, mode=self.provider.mode, responses=0, valid=0)
        feedback = {}
        seen = set()
        reserve = 4.0 if self.provider.mode == "live" else 0.0

        async def log(label, **fields):
            await self.audit.record(run, k, label, **fields)

        try:
            async with asyncio.timeout(self.cfg.run_budget):
                await log("INGESTED", revision=event.revision, mode=self.provider.mode)
                if self.cfg.repository_mode and self.cfg.publish:
                    raise ValueError("Offline evaluation cannot publish")
                resolver = locate if self.cfg.repository_mode else diagnose
                root = self.cfg.target_root.resolve()
                if self.cfg.repository_mode and not self.cfg.repository_focus:
                    context = await resolve(event.log, root, self.runner)
                else:
                    context = resolver(event.log, root)
                path = context["path"]
                if self.cfg.repository_mode:
                    context["visible_example"] = visible_example(root, event.log)
                file = root / path
                if file.resolve() != file or file.stat().st_size > 150000:
                    raise ValueError("unusable source")
                code = file.read_bytes().decode()
                if self.cfg.repository_mode and self.cfg.repository_focus:
                    focus(context, code, *self.cfg.repository_focus)
                elif self.cfg.repository_mode:
                    context["autonomous"] = True
                    await refine(context, root, code, self.runner)
                    await log(
                        "AUTO_DIAGNOSIS",
                        location=context["location"],
                        function=context["function"],
                    )
                context.update(
                    slice_context(code, context["line"], event.dependency_diff),
                    incident_id="TIR-" + run,
                )
                if context.get("autonomous"):
                    context["visible_reproducer"] = reproducer(root, event.log)
                    neighbors = await neighborhood(
                        context, root, code, self.runner, log
                    )
                    if neighbors:
                        context["related_failures"] = neighbors
                    await search(context, root, code, self.runner, self.policy, log)
                await log(
                    "LOCALIZED",
                    path=path,
                    line=context["line"],
                    location=context["location"],
                )
                compact = (
                    context.get("autonomous")
                    and self.cfg.decoding == "ollama"
                    and self.provider.mode == "live"
                )
                history = []
                for k in range(1, self.cfg.attempts + 1):
                    available = (
                        self.cfg.run_budget - (time.monotonic() - start) - reserve
                    )
                    if available <= 2 and reserve:
                        result["reason"] = "insufficient verification time"
                        await log("BUDGET_STOP", remaining_s=available + reserve)
                        k -= 1
                        break
                    await log("ATTEMPT", available_s=available, reserve_s=reserve)
                    schema = CandidateCodePatchDTO
                    convert = None
                    if compact:
                        remember(history, feedback)
                        schema = Review if context.get("verified_edit") else Edit

                        def convert(choice):
                            return bind(choice, context, code)

                        prompt = local_prompt(context, code, history)
                    else:
                        prompt = render(
                            context, feedback, repository=self.cfg.repository_mode
                        )
                    try:
                        async with asyncio.timeout(max(available, 0)):
                            dto = await request(
                                self.provider,
                                self.audit,
                                run,
                                k,
                                prompt,
                                schema,
                                convert=convert,
                            )
                    except TimeoutError:
                        result["reason"] = "generation budget exhausted"
                        raise
                    except ValidationError as e:
                        result["responses"] += 1
                        feedback = {"invalid_fields": [x["loc"] for x in e.errors()]}
                        await log("REJECTED", **feedback)
                        continue
                    except ValueError as e:
                        if not compact:
                            raise
                        result["responses"] += 1
                        feedback = {"reason": str(e)}
                        if schema is Review:
                            feedback["replacement"] = context.pop("verified_edit")[
                                "replacement"
                            ]
                        await log("REJECTED", **feedback)
                        continue
                    except (httpx.TimeoutException, httpx.NetworkError):
                        feedback = {"reason": "temporary provider failure"}
                        continue
                    result["responses"] += 1
                    result["valid"] += 1
                    await log("SYNTHESIZED")
                    feedback = {"replacement": dto.patched_code_block}
                    if compact:
                        feedback["original"] = dto.original_code_block
                    try:
                        candidate = apply(dto, context, code)
                    except ValueError as e:
                        feedback["reason"] = str(e)
                        await log("REJECTED", reason=str(e))
                        continue
                    if compact:
                        try:
                            proposal = ast.dump(ast.parse(candidate))
                            if proposal == ast.dump(ast.parse(code)):
                                feedback["reason"] = (
                                    "No executable change. Modify the faulty operation."
                                )
                                await log("REJECTED", reason=feedback["reason"])
                                continue
                        except SyntaxError as exc:
                            feedback["reason"] = (
                                f"Syntax at line {exc.lineno}: {exc.msg}"
                            )
                            await log("REJECTED", reason=feedback["reason"])
                            continue
                    else:
                        proposal = (candidate, dto.confidence_score >= 0.75)
                    if proposal in seen:
                        if context.get("autonomous") and k < self.cfg.attempts:
                            feedback["reason"] = (
                                "Repeated candidate. Discard this approach and target a different operation."
                            )
                            await log("DUPLICATE_RETRY")
                            continue
                        result["reason"] = "duplicate patch"
                        await log("DUPLICATE")
                        break
                    seen.add(proposal)
                    errors = inspect_source(candidate, code)
                    if errors:
                        feedback["ast_violations"] = errors
                        await log(
                            "GUARDRAIL_AUDITED", ast_violations=errors, opa_result=None
                        )
                        continue
                    diff, facts = changes(path, code, candidate, dto.confidence_score)
                    allowed = await self.policy.allow(facts)
                    await log(
                        "GUARDRAIL_AUDITED",
                        ast_violations=[],
                        opa_result=allowed,
                        facts=facts,
                        patch_sha256=digest(diff),
                    )
                    if not allowed:
                        if compact:
                            context.pop("verified_edit", None)
                        feedback.update(reason="policy denial", facts=facts)
                        continue
                    verification_start = time.monotonic()
                    tests = await self.runner.run(root, path, candidate)
                    await log(
                        "VERIFY_TIME", seconds=time.monotonic() - verification_start
                    )
                    await log("SANDBOX", **tests)
                    if not tests["passed"]:
                        feedback.update(tests)
                        continue
                    if context.get("related_failures"):
                        residual = await neighborhood(
                            context, root, candidate, self.runner, log
                        )
                        if residual:
                            feedback.update(
                                reason="Related arithmetic errors remain",
                                failures=residual,
                            )
                            continue
                    await log("SANDBOX_VERIFIED")
                    body = report(
                        self.reports, run, event.revision, dto, diff, tests, k
                    )
                    if self.cfg.publish and self.provider.mode == "live":
                        result["pr"] = await dispatch(
                            self.cfg, run, event.revision, path, code, candidate, body
                        )
                    result["patch_sha256"] = digest(diff)
                    state = "DISPATCHED" if "pr" in result else "REPORTED"
                    break
        except Exception as e:
            result["error"] = type(e).__name__
        result.update(state=state, k=k, seconds=round(time.monotonic() - start, 5))
        await log(state, outcome=result)
        return result
