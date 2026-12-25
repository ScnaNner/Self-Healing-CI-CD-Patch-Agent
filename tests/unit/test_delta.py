import pytest

from self_healing_agent.diagnostics.repository import locate
from self_healing_agent.guardrails.ast_security_filter import inspect_source


def test_relative_exports(tmp_path):
    pkg = tmp_path / "src/pkg"
    pkg.mkdir(parents=True)
    init = pkg / "__init__.py"
    init.write_text("from ._impl import convert as public")
    (pkg / "_impl.py").write_text("def convert(x): return x")
    log = "    assert pkg.public(item) == 10\nE   AssertionError: assert 1 == 10"
    ctx = locate(log, tmp_path)
    assert (ctx["path"], ctx["function"]) == ("src/pkg/_impl.py", "convert")
    for other in [
        "from ..lib import public",
        "from .a import public\nfrom .b import public",
        "from outside import public",
    ]:
        init.write_text(other)
        with pytest.raises(ValueError):
            locate(log, tmp_path)


def test_indexed_assertion_preserves_frame(tmp_path):
    log = "    assert Data.make(x)[i]==3\nsrc/pkg/version.py:6: in __getitem__\nE   AttributeError: missing"
    ctx = locate(log, tmp_path)
    assert ctx["line"] == 6 and ctx["function"] == "__getitem__"
    assert ctx["location"] == "traceback"


def test_existing_risks_and_scope():
    old = "import os as platform\ndef read(x):\n    if x:\n        return open(x)\n    return 1\n"
    assert not inspect_source(old.replace("return 1", "return 2"), old)
    assert not inspect_source("# shifted\n" + old, old)
    assert not inspect_source(old.replace("open(x)", "None"), old)
    for change in [
        old.replace("open(x)", "open('other')"),
        old.replace("if x:", "if True:"),
        old.replace("read(x)", "another(x)"),
        old + "open(x)\n",
        old + "platform.listdir()\n",
        old + "import os as platform\n",
    ]:
        assert inspect_source(change, old)
    assert inspect_source(old + "import math\n", old) == ["new import"]


def test_multiplicity_and_alias():
    old = "from pathlib import Path as P\nread = P\nread('ok')\n"
    assert inspect_source(old + "read('ok')\n", old) == ["read"]
    assert inspect_source(old + "read('new')\n", old) == ["read"]
    assert inspect_source("pass", "bad: !") == ["syntax"]
