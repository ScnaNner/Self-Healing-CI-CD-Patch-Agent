import pytest

from benchmarks.independent import build
from self_healing_agent.diagnostics.ast_slicer import slice_context
from self_healing_agent.diagnostics.exports import diagnose
from self_healing_agent.llm.prompt_registry import render


def test_export(tmp_path):
    pkg = tmp_path / "src/pkg"
    pkg.mkdir(parents=True)
    log = "    assert pkg.size(x) == expected\nE   AssertionError: assert 0 == 1"
    with pytest.raises(ValueError):
        diagnose(log, tmp_path)
    init = pkg / "__init__.py"
    init.write_text("from pkg.core import size\nfrom pkg.other import size")
    with pytest.raises(ValueError):
        diagnose(log, tmp_path)
    init.write_text("from pkg.core import size")
    with pytest.raises(ValueError):
        diagnose(log, tmp_path)
    (pkg / "core.py").write_text("def size(x):return 0")
    assert diagnose(log, tmp_path)["path"] == "src/pkg/core.py"
    with pytest.raises(ValueError):
        diagnose(log + "\n" + log, tmp_path)
    (pkg / "core.py").write_text("def other(x):return 1")
    with pytest.raises(ValueError):
        diagnose(log, tmp_path)


def test_scope():
    s = slice_context(
        "import operator as op\ndef invert(x):\n    from operator import broken\n",
        3,
        "",
    )
    assert s["scope"].strip() == "from operator import broken"
    assert s["enclosing_signature"] == "invert(x)"
    assert "op" in s["imports"][0]
    p = render(dict(s, exception="ImportError"), {})
    assert p["prompt_template_version"] == "2.0"
    assert p["few_shot_ids"] == ["reuse"]


def test_hidden():
    for i in range(1, 51):
        code, n = build(i)
        assert n >= 3
        assert build(i) == (code, n)
        compile(code, "checks", "exec")
    assert "33" in build(38)[0]


def test_compare():
    from benchmarks.compare import paired

    a = [dict(case=i, passed=i in (1, 3)) for i in range(1, 51)]
    b = [dict(case=i, passed=i in (2, 3)) for i in range(1, 51)]
    results = paired(a, b)
    assert results["loss"] == [1] and results["gain"] == [2] and results["both"] == [3]
    with pytest.raises(ValueError):
        paired(a, b[:-1])
