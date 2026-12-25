import ast

import pytest

from self_healing_agent.config import Settings
from self_healing_agent.diagnostics.repository import (
    forwarded_module,
    locate,
    read_source,
    symptom_scope,
    visible_example,
)
from self_healing_agent.diagnostics.traceback_parser import parse
from self_healing_agent.llm.prompt_registry import render


def test_offline_settings():
    assert Settings(_env_file=None, repository_mode=False).run_budget == 44
    assert Settings(_env_file=None, repository_mode=True).run_budget == 420
    with pytest.raises(ValueError):
        Settings(_env_file=None, deadline=420)
    assert (
        render({}, {}, repository=True)["prompt_template_version"] == "2.1-repository"
    )


def test_qualified_and_option_flow(tmp_path):
    pkg = tmp_path / "src/pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "from pkg.layout import convert\ndef format(x,lines): return once(x,lines)\ndef once(x,lines): return convert(x, lines)"
    )
    (pkg / "layout.py").write_text(
        "def convert(x, lines):\n    return join_decorators(x)\ndef join_decorators(x):\n    return x"
    )
    log = """    assert pkg.format(src,lines=[1]) == expected
src/pkg/__init__.py:2: in format
src/pkg/parser.py:17: in read
E   pkg.parser.InvalidInput: unexpected @tag def name"""
    assert parse(log)["exception"] == "InvalidInput"
    result = locate(log, tmp_path)
    assert result["path"] == "src/pkg/layout.py"
    assert result["function"] == "convert"
    assert "def join_decorators" in result["read_only_context"]
    assert (
        locate(log.replace("in format", "in other"), tmp_path)["path"]
        == "src/pkg/parser.py"
    )
    with pytest.raises(ValueError):
        read_source(tmp_path, "src/../other.py")
    (pkg / "link.py").symlink_to(pkg / "layout.py")
    with pytest.raises(ValueError):
        read_source(tmp_path, "src/pkg/link.py")


def test_unique_inference():
    with pytest.raises(ValueError, match="ambiguous module"):
        forwarded_module(
            ast.parse(
                "from pkg.a import a\nfrom pkg.b import b\ndef f(x): return a(x)+b(x)"
            ),
            "pkg",
            "f",
            {"x"},
        )
    with pytest.raises(ValueError, match="no unique"):
        symptom_scope("def a():return decorator\ndef b():return decorator", "@foo")
    with pytest.raises(ValueError, match="no symptom"):
        symptom_scope("def a():return 1", "bad")
    fn, helper = symptom_scope(
        "def a():return fmt_skip() # fmt: skip\ndef fmt_skip():return FMT_SKIP # fmt: skip",
        "fmt: skip",
    )
    assert fn.name == "a" and "def fmt_skip" in helper


def test_visible_example(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    path = tests / "test_x.py"
    path.write_text(
        "@pytest.mark.parametrize('args,expected',[([1],2),([2],3)])\ndef test_x(args,expected):\n    assert f(args)==expected"
    )
    log = "tests/test_x.py:3: in test_x\nFAILED tests/test_x.py::test_x[args1-3]"
    assert visible_example(tmp_path, log) == "args,expected = ([2], 3)"
    assert visible_example(tmp_path, log.replace("args1", "args9")) == ""
    assert visible_example(tmp_path, log.replace("test_x.py", "../test_x.py")) == ""
    path.write_text("def test_x():\n    src='input'\n    assert f(src)")
    assert visible_example(tmp_path, log) == "src = 'input'"


def test_guided_scope_stays_inside_module():
    from self_healing_agent.diagnostics.repository import focus

    ctx = {
        "location": "inferred option flow",
        "path": "src/pkg/layout.py",
        "read_only_context": "old",
    }
    focus(
        ctx,
        "def entry(): return wrap()\ndef wrap(): return 0",
        "wrap",
        "observed failure\nsecret=abc",
    )
    assert ctx["path"] == "src/pkg/layout.py" and ctx["line"] == 2
    assert "read_only_context" not in ctx and "abc" not in ctx["diagnostic_observation"]
    with pytest.raises(ValueError):
        focus(ctx, "def entry():pass", "other", "note")
    with pytest.raises(ValueError):
        focus(ctx, "def entry():pass\ndef entry():pass", "entry", "note")


def test_runtime_evidence():
    import json

    from self_healing_agent.diagnostics.runtime_trace import instrument, rank

    src = "def f(x):\n    x.copy()\n\ndef g(x):\n    x.clear()\n"
    traced, sites = instrument(src)
    compile(traced, "probe", "exec")
    assert sites == {1: "f", 4: "g"}

    def record(site, text, left=""):
        return "TRACE_ARG " + json.dumps(dict(line=site, text=text, left=left))

    first = record(1, "alpha")
    second = record(4, "alpha beta")
    assert rank(first + "\n" + second, sites, "error alpha beta")[:2] == (4, "g")
    assert rank(first + "\n" + record(4, "alpha"), sites, "alpha") is None
    assert rank("TRACE_ARG invalid\n" + record(42, "alpha"), sites, "alpha") is None
    assert rank(record(1, "other", "first fragment"), sites, "fragment")[:2] == (1, "f")
    assert rank(first, sites, "unrelated") is None
    prompt = render({"autonomous": True}, {}, repository=True)
    assert prompt["prompt_template_version"] == "2.9-auto"
    assert not prompt["few_shot_ids"]


@pytest.mark.asyncio
async def test_probe_only_uses_source_symbols(tmp_path):
    from self_healing_agent.diagnostics.runtime_trace import experiments

    class Runner:
        async def run(self, root, path, variant):
            assert "item.children[0].type == TAG" in variant
            compile(variant, "probe", "exec")
            return dict(tests=2, passed=True)

    code = "TAG=1\ndef visit(item) -> None:\n    item.update()\n"
    ctx = dict(path="src/sample.py", line=2)
    await experiments(ctx, tmp_path, code, Runner(), '{"symbols":["UNRECOGNIZED"]}')
    assert "branch_probes" not in ctx
    await experiments(ctx, tmp_path, code, Runner(), '{"symbols":["TAG"]}')
    assert ctx["branch_probes"][0]["passed"]


def test_expression_reuse():
    from self_healing_agent.diagnostics.runtime_trace import display_variants

    src = 'def render(n):\n    if n: return f"result {n}"\n    return f"{int(n)}"\n'
    line, old, new, variant = next(display_variants(src, 1))
    assert (line, old, new) == (2, "n", "int(n)")
    assert variant == src.replace("result {n}", "result {int(n)}")
    assert not list(display_variants(src.replace("int(n)", "other(n)"), 1))


def test_index_search_uses_live_bounds():
    from self_healing_agent.diagnostics.runtime_trace import index_probes

    code = """def display(q,radix,labels,pattern):
    level = min(1,len(labels))
    return pattern % (q / radix ** level) + labels[level-1]
"""
    variants = list(index_probes(code, 1, ["q 0.25", "radix 16", "level 1"]))
    assert len(variants) == 2
    for info, variant in variants:
        assert "radix" in info["condition"]
        assert "16" not in variant
        compile(variant, "candidate", "exec")
    assert not list(index_probes(code, 1, []))
    assert not list(index_probes(code.replace("q /", "f(q) /"), 1, ["radix 16"]))
