"""Small local models supply only decisions. Bind immutable metadata in the host."""

import ast
import difflib
import json
from pathlib import Path
from typing import Literal

from pydantic import Field

from self_healing_agent.diagnostics.correctness import scopes
from self_healing_agent.schemas.dto import CandidateCodePatchDTO, Strict


class Review(Strict):
    decision: Literal["test_candidate", "reject"]
    confidence: float = Field(ge=0, le=1)
    diagnosis: str = Field(min_length=30, max_length=300)


class Edit(Strict):
    diagnosis: str = Field(min_length=30, max_length=600)
    first_line: int = Field(ge=1)
    last_line: int = Field(ge=1)
    replacement: str = Field(min_length=1, max_length=4000)
    confidence: float = Field(ge=0, le=1)


def local_prompt(context, code, history):
    fn, helpers = scopes(code, context["line"])
    lines = code.splitlines()
    if not fn:
        raise ValueError("no function for local editing")
    start = min([fn.lineno] + [d.lineno for d in fn.decorator_list])
    data = {
        k: context[k]
        for k in (
            "path",
            "function",
            "exception",
            "line",
            "message",
            "visible_reproducer",
            "autonomous",
            "verified_edit",
            "observed_field",
            "related_failures",
            "branch_probes",
            "numeric_trace",
            "expression_probe",
            "observed_argument",
        )
        if k in context
    }
    if "message" in data:
        message = data.pop("message")
        errors = [s[1:].strip() for s in message.splitlines() if s.startswith("E ")]
        data["before_failure"] = (errors[0] if errors else message)[:300]
    data["source"] = "\n".join(
        f"{i}|{lines[i - 1]}" for i in range(start, fn.end_lineno + 1)
    )
    data["helpers_read_only"] = "\n".join(
        "\n".join(lines[h.lineno - 1 : h.end_lineno]) for h in helpers.values()
    )[:1800]
    data["imports"] = context["imports"][:15]
    guards = [
        n
        for n in ast.walk(fn)
        if isinstance(n, ast.If)
        and any(
            isinstance(child, ast.Return) and child.lineno == context["line"]
            for child in n.body
        )
    ]
    if guards:
        data["observed_return_guard"] = ast.unparse(guards[-1].test)
    template = "local_edit.j2"
    if "verified_edit" in data:
        trial = data.pop("verified_edit")
        before = context["scope"]
        after = before.replace(trial["original"], trial["replacement"], 1)
        data["candidate_diff"] = "".join(
            difflib.unified_diff(
                before.splitlines(True), after.splitlines(True), "before", "after", n=8
            )
        )
        data["linked_changes"] = trial["linked"]
        for key in ("source", "imports", "line", "observed_return_guard"):
            data.pop(key, None)
        data["sandbox_result"] = {
            "before": "failed",
            "after": "passed visible tests",
            "independent": "unknown",
        }
        template = "local_review.j2"
    return dict(
        prompt_template_version="3.2-local",
        few_shot_ids=[],
        rendered_system_prompt=(Path("prompts") / template).read_text(),
        rendered_user_prompt=json.dumps(
            dict(context=data, failed_attempts=history), separators=(",", ":")
        ),
    )


def bind(choice, context, code):
    if isinstance(choice, Review):
        if choice.decision != "test_candidate":
            raise ValueError("model declined trial")
        variant = context["verified_edit"]
        old, new = variant["original"], variant["replacement"]
    else:
        first, last = choice.first_line, choice.last_line
        lines = code.splitlines()
        if not first <= last <= len(lines) or last - first >= 40:
            raise ValueError("invalid inclusive line range")
        old = "\n".join(lines[first - 1 : last])
        new = choice.replacement.rstrip("\n")
        if not old.strip() or old not in context["scope"]:
            raise ValueError("outside function scope")
        # Recover the original base indent if a model returned a flush-left block.
        indent = old[: len(old) - len(old.lstrip(" "))]
        if indent and new and not new.startswith(" "):
            new = "\n".join(indent + s if s else s for s in new.splitlines())
        # If the model supplied only a new condition, keep the existing suite.
        if first < last and "\n" not in new and new.lstrip().startswith("if "):
            try:
                header = ast.parse(new.lstrip() + "\n    pass")
            except SyntaxError:
                header = None
            if (
                header
                and isinstance(header.body[0], ast.If)
                and any(
                    isinstance(n, ast.If)
                    and n.lineno == first
                    and n.test.end_lineno == first
                    and n.end_lineno == last
                    for n in ast.walk(ast.parse(code))
                )
            ):
                old = lines[first - 1]
    kind = context["exception"]
    return CandidateCodePatchDTO(
        diagnosis=choice.diagnosis,
        root_cause_category="TYPE_MISMATCH_OR_ATTRIBUTE_ERROR"
        if kind in {"TypeError", "AttributeError"}
        else "LOGIC_OR_BOUNDARY_REGRESSION",
        ieee829_incident=dict(
            incident_id=context["incident_id"],
            exception_type=kind,
            faulty_file_path=context["path"],
            faulty_line_number=context["line"],
            severity="MEDIUM",
        ),
        target_file_path=context["path"],
        original_code_block=old,
        patched_code_block=new,
        confidence_score=choice.confidence,
    )


def remember(history, feedback):
    if not feedback:
        return
    item = {
        k: str(feedback[k])[:480]
        for k in (
            "reason",
            "original",
            "replacement",
            "ast_violations",
            "invalid_fields",
        )
        if k in feedback
    }
    if "feedback" in feedback:
        item["test_failure"] = (
            "\n".join(
                s for s in feedback["feedback"].splitlines() if s.startswith("E ")
            )[:350]
            or feedback["feedback"][-300:]
        )
    history.append(item)
