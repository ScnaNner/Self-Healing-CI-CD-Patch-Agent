import json

import pytest

from self_healing_agent.diagnostics.correctness import proposals
from self_healing_agent.llm.local_edit import Edit, Review, bind, local_prompt, remember
from self_healing_agent.llm.orchestrator import apply

DIAG = "The original comparison drops an allowed boundary value."
CODE = """def helper(y):
    return y + 1
def take(y):
    if y < 0:
        return helper(y)
    return y
"""


@pytest.fixture
def context():
    return dict(
        scope=CODE[CODE.index("def take") :],
        line=5,
        incident_id="TIR-123",
        path="src/widget.py",
        exception="AssertionError",
        imports=[],
        autonomous=True,
    )


def test_scoped_binding(context):
    edit = Edit(
        diagnosis=DIAG,
        confidence=0.91,
        first_line=4,
        last_line=4,
        replacement="if y <= 0:",
    )
    dto = bind(edit, context, CODE)
    assert apply(dto, context, CODE) == CODE.replace("y <", "y <=")
    assert dto.ieee829_incident.faulty_line_number == 5
    for start, end in [(2, 2), (5, 4), (5, 20)]:
        with pytest.raises(ValueError):
            bind(
                edit.model_copy(update=dict(first_line=start, last_line=end)),
                context,
                CODE,
            )


def test_review_and_refusal(context):
    context["verified_edit"] = dict(
        original="    if y < 0:", replacement="    if y <= 0:", linked=[]
    )
    review = Review(diagnosis=DIAG, confidence=0.86, decision="test_candidate")
    assert apply(bind(review, context, CODE), context, CODE) == CODE.replace(
        "y <", "y <="
    )
    with pytest.raises(ValueError, match="declined"):
        bind(review.model_copy(update={"decision": "reject"}), context, CODE)


def test_prompt_and_history(context):
    history = []
    remember(history, {})
    remember(
        history, dict(original="a", replacement="b", feedback="primary\nE actual value")
    )
    remember(history, dict(reason="No change"))
    packet = json.loads(local_prompt(context, CODE, history)["rendered_user_prompt"])
    assert len(packet["failed_attempts"]) == 2
    assert packet["failed_attempts"][0]["test_failure"] == "E actual value"
    assert packet["context"]["observed_return_guard"] == "y < 0"
    assert "def helper" in packet["context"]["helpers_read_only"]
    assert "def helper" not in packet["context"]["source"]


@pytest.mark.parametrize(
    "source,line,kind,expected",
    [
        (
            """def add(self, values):
    if isinstance(values, str):
        self.entries = list(map(Entry, values.split()))
    else:
        self.entries = list(values)
""",
            3,
            "AttributeError",
            "Entry(item)",
        ),
        (
            """def display(meta):
    if 'color' in meta:
        paint(meta['color'])
        del meta['color']
""",
            3,
            "TypeError",
            "if meta['color'] is not None:",
        ),
        (
            """def same(p,q):
    if skip(p,q):
        return False
    return p == q
def skip(a,b):
    return isinstance(a, bytes) or isinstance(b, bytes)
""",
            4,
            "AssertionError",
            "isinstance(q, bytes)",
        ),
    ],
)
def test_source_transformations(source, line, kind, expected):
    ctx = dict(
        scope=source,
        line=line,
        visible_reproducer="",
        exception=kind,
        message="NoneType",
    )
    (edit,) = proposals(ctx, source)
    assert expected in edit["replacement"]
    changed = source.replace(edit["original"], edit["replacement"])
    compile(changed, "probe", "exec")
    if kind == "TypeError":
        assert changed.endswith("        del meta['color']\n")
    ctx["exception"] = "OtherError"
    assert not list(proposals(ctx, source))


async def test_local_retry_sequence(tmp_path):
    from unittest.mock import AsyncMock

    from self_healing_agent.config import Settings
    from self_healing_agent.llm.client import ReplayClient
    from self_healing_agent.llm.orchestrator import Agent
    from self_healing_agent.schemas.dto import Failure
    from self_healing_agent.telemetry.prompt_logger import PromptAuditLogger

    root = tmp_path.resolve()
    (root / "src").mkdir()
    (root / "src/widget.py").write_text(CODE)
    settings = Settings(
        _env_file=None, repository_mode=True, decoding="ollama", target_root=root
    )
    event = Failure(
        conclusion="failure",
        revision="a" * 40,
        log="src/widget.py:5: in take\nAssertionError: value",
    )
    for number, first in enumerate(["if y < 0:", "if y:(", "if y > 0:"]):
        edits = [first, "if y > 0:", "if y <= 0:"]
        client = ReplayClient(
            [
                Edit(
                    diagnosis=DIAG,
                    confidence=0.91,
                    first_line=4,
                    last_line=4,
                    replacement=s,
                ).model_dump_json()
                for s in edits
            ]
        )
        client.mode = "live"
        policy = AsyncMock()
        policy.allow.return_value = True
        runner = AsyncMock()
        runner.run.side_effect = [
            dict(passed=False, tests=1, feedback="E wrong"),
            dict(passed=True, tests=1, sandbox_exit_code=0, failed_or_skipped=0),
        ]
        log = root / f"{number}.jsonl"
        agent = Agent(
            settings, client, policy, runner, PromptAuditLogger(log), root / "reports"
        )
        result = await agent.run(f"trial{number}", event)
        assert result["state"] == "REPORTED"
        assert runner.run.await_count == 2
        requests = [
            r
            for r in map(json.loads, log.read_text().splitlines())
            if r["event"] == "request"
        ]
        assert (
            len(json.loads(requests[-1]["rendered_user_prompt"])["failed_attempts"])
            == 2
        )


def test_preserve_suite(context):
    edit = Edit(
        diagnosis=DIAG,
        confidence=0.87,
        first_line=4,
        last_line=5,
        replacement="if y <= 0:",
    )
    assert apply(bind(edit, context, CODE), context, CODE) == CODE.replace(
        "y <", "y <="
    )


def test_review_only_diff(context):
    context["verified_edit"] = dict(
        original="    if y < 0:", replacement="    if y <= 0:", linked=[]
    )
    data = json.loads(local_prompt(context, CODE, [])["rendered_user_prompt"])[
        "context"
    ]
    assert "+    if y <= 0:" in data["candidate_diff"]
    assert "source" not in data


def test_token_stream():
    src = """def parse(text):
    parts = text.split()
    for pos, element in enumerate(parts):
        if element[-1] == '!':
            return pos
    return -1
"""
    ctx = dict(
        scope=src,
        line=5,
        visible_reproducer="",
        location="observed return",
        exception="AssertionError",
    )
    (edit,) = proposals(ctx, src)
    assert "pos + 1 >= len(parts)" in edit["replacement"]
    compile(src.replace(edit["original"], edit["replacement"]), "probe", "exec")
    for other in [
        src.replace("split()", 'split(",")'),
        src.replace("enumerate(parts)", "enumerate(parts, 1)"),
        src.replace("[-1]", "[0]"),
    ]:
        assert not list(proposals(dict(ctx, scope=other), other))
