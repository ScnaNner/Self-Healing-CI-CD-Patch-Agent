"""Exercise diagnostics at the sandbox boundary with controlled runner evidence."""

import ast
import json
from unittest.mock import AsyncMock

import pytest

from self_healing_agent.diagnostics.correctness import neighborhood
from self_healing_agent.diagnostics.runtime_trace import refine, values
from self_healing_agent.sandbox.docker_runner import DockerRunner


@pytest.fixture
def runner():
    return DockerRunner(client=object(), real=True)


@pytest.fixture
def example(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    case = tests / "test_size.py"
    expression = "assert size(4, step=1.0) == [4]"
    case.write_text("from sizes import size\ndef test_size():\n    " + expression)
    return dict(
        exception="OverflowError",
        visible_reproducer=expression,
        path="src/sizes.py",
        scope="raise ValueError('limit')",
    )


async def test_growth_probe_then_domain_validation(
    tmp_path, runner, example, monkeypatch
):
    original = (tmp_path / "tests/test_size.py").read_text()
    log = AsyncMock()

    async def run(self, root, path, code):
        assert root != tmp_path and self.image == runner.image
        staged = (root / "tests/test_size.py").read_text()
        ast.parse(staged)
        assert staged.startswith(original)
        first = code == "before"
        assert ("SAMPLE_0" in staged) == first
        assert ("No domain error" in staged) != first
        fail = '<failure message="overflow"/>' if first else ""
        self.evidence.mkdir()
        (self.evidence / "report.xml").write_text(
            f'<testsuite><testcase name="test_nearby_0">{fail}</testcase>'
            '<testcase name="test_nearby_1"/></testsuite>'
        )
        (self.evidence / "pytest.log").write_text("SAMPLE_0 [2, 10, 100]\n")
        return {"tests": 3}

    monkeypatch.setattr(DockerRunner, "run", run)
    errors = await neighborhood(example, tmp_path, "before", runner, log)
    assert len(errors) == 1 and errors[0]["divergent"]
    assert errors[0]["call"] == "size(5, step=1.0)"
    assert errors[0]["sizes"] == [2, 10, 100]
    example["related_failures"] = errors
    assert await neighborhood(example, tmp_path, "after", runner, log) == []
    assert log.await_count == 2 and log.await_args.kwargs["failures"] == []
    assert (tmp_path / "tests/test_size.py").read_text() == original


@pytest.mark.parametrize(
    "result",
    [
        "",
        '<testcase name="test_nearby_0"><skipped/></testcase>',
        '<testcase name="test_nearby_0"><error/></testcase>',
    ],
)
async def test_incomplete_probe_fails_closed(
    tmp_path, runner, example, monkeypatch, result
):
    async def run(self, *args):
        self.evidence.mkdir()
        (self.evidence / "report.xml").write_text(f"<testsuite>{result}</testsuite>")
        (self.evidence / "pytest.log").write_text("")
        return {"tests": 0}

    monkeypatch.setattr(DockerRunner, "run", run)
    with pytest.raises(ValueError, match="Incomplete generated probe"):
        await neighborhood(example, tmp_path, "", runner, AsyncMock())


async def test_probe_requires_single_suite_and_import(
    tmp_path, runner, example, monkeypatch
):
    mock = AsyncMock()
    monkeypatch.setattr(DockerRunner, "run", mock)
    for expr in ["assert size(x) == 1", "assert unrelated(4)==5"]:
        assert (
            await neighborhood(
                dict(example, visible_reproducer=expr),
                tmp_path,
                "",
                runner,
                AsyncMock(),
            )
            == []
        )
    (tmp_path / "tests/test_other.py").touch()
    assert await neighborhood(example, tmp_path, "", runner, AsyncMock()) == []
    mock.assert_not_awaited()


@pytest.mark.parametrize("status,expected", [(0, False), (1, True), (2, False)])
async def test_localize_only_failing_trace(
    tmp_path, runner, monkeypatch, status, expected
):
    src = """CONST = 1
def untouched(n):
    return n
def normalize(node):
    if node.type == CONST:
        node.clear()
"""
    ctx = dict(
        location="inferred option flow",
        path="src/tree.py",
        message="mismatch: example",
        read_only_context="prior",
    )

    async def run(self, root, path, code):
        assert "_repair_snapshot(4, node)" in code
        assert "_repair_snapshot(2, n)" not in code
        data = dict(line=4, text="example", left="", symbols=[])
        (self.evidence / "pytest.log").write_text("TRACE_ARG " + json.dumps(data))
        return {"sandbox_exit_code": status}

    monkeypatch.setattr(DockerRunner, "run", run)
    await refine(ctx, tmp_path, src, runner)
    assert ("observed_argument" in ctx) == expected
    assert ("read_only_context" in ctx) != expected
    if expected:
        assert (ctx["line"], ctx["function"]) == (4, "normalize")


async def test_scalar_trace_avoids_secrets_and_limits_history(
    tmp_path, runner, monkeypatch
):
    src = """def convert(x):
    secret_key = 44
    amount: float = x
    return amount
"""

    async def run(self, root, path, code):
        ast.parse(code)
        assert "TRACE_NUMBER amount" in code and "TRACE_NUMBER secret_key" not in code
        (self.evidence / "pytest.log").write_text(
            "noise\n" + "".join(f"TRACE_NUMBER amount {i}\n" for i in range(20))
        )
        return {"sandbox_exit_code": 1}

    monkeypatch.setattr(DockerRunner, "run", run)
    ctx = dict(line=1, path="src/math.py")
    await values(ctx, tmp_path, src, runner)
    assert ctx["numeric_trace"] == [f"amount {i}" for i in range(5, 20)]


async def test_display_probe_retains_passing_conversion(tmp_path, runner, monkeypatch):
    src = """def display(n):
    return f'{n} and {int(n)}'
"""
    ctx = dict(line=1, path="src/view.py")
    mock = AsyncMock(return_value={"passed": True, "tests": 3})
    monkeypatch.setattr(runner, "run", mock)
    await values(ctx, tmp_path, src, runner)
    assert ctx["expression_probe"]["replacement"] == "int(n)"
    assert ctx["line"] == 2 and mock.await_args.args[-1].count("{int(n)}") == 2
