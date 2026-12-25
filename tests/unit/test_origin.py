import json

import pytest

from self_healing_agent.diagnostics.origin import (
    instrument_assertion,
    resolve,
    resolve_chain,
)


def test_single_comparison():
    source = 'def test_distance():\n    assert distance("α") == 3\n'
    traced, assertion = instrument_assertion(source, 2, "test_distance")
    compile(traced, "synthetic", "exec")
    assert "lambda: distance" in traced and "distance" in assertion
    for sample in ["assert value", "assert item == 0", "pass"]:
        with pytest.raises(ValueError):
            instrument_assertion("def test_n():\n    " + sample, 2, "test_n")


def test_follow_only_forwarded_result(tmp_path):
    (tmp_path / "src").mkdir()
    path = "src/adapter.py"
    (tmp_path / path).write_text("""def load():
    x = convert()
    return x
def convert():
    return flag()
def flag():
    return value() > 0
def value():
    return 1
""")
    rows = [
        [path, 3, "load", 2],
        [path, 5, "convert", 5],
        [path, 7, "flag", 7],
        [path, 9, "value", None],
    ]
    output = "RETURN_CHAIN " + json.dumps(rows)
    assert resolve_chain(tmp_path, output)["function"] == "flag"
    for bad in [
        output + "\n" + output,
        output.replace(path, "../outside.py"),
        output.replace("load", "unknown"),
        "RETURN_CHAIN []",
        "RETURN_CHAIN [3]",
        "RETURN_CHAIN [[1,2,3,4]]",
    ]:
        with pytest.raises(ValueError):
            resolve_chain(tmp_path, bad)


async def test_indexed_argument(tmp_path):
    (tmp_path / "src").mkdir()
    file = tmp_path / "src/render.py"
    file.write_text("""def show(record):
    return encode(record[0])
def encode(x):
    return pack(x)
def pack(x):
    return bytes(x)
""")
    log = """src/render.py:2: in show
src/render.py:4: in encode
src/render.py:6: in pack
E   TypeError: unexpected NoneType"""
    assert (await resolve(log, tmp_path, None))["function"] == "show"
    file.write_text(file.read_text().replace("pack(x)\n", "pack(other)\n"))
    assert (await resolve(log, tmp_path, None))["function"] == "pack"


async def test_initializer_evidence(tmp_path):
    (tmp_path / "src").mkdir()
    file = tmp_path / "src/cart.py"
    file.write_text("""class Cart:
    def __init__(self, items):
        self.products = list(items)
    def total(self):
        for item in self.products:
            price(item)
def price(p):
    return p.cost
""")
    log = """    assert Cart(items).total()
src/cart.py:6: in total
src/cart.py:8: in price
E   AttributeError: 'int' object has no attribute 'cost'"""
    assert (await resolve(log, tmp_path, None))["function"] == "__init__"
    for bad in [log.replace("Cart(items)", "existing"), log.replace("cost", "tax")]:
        assert (await resolve(bad, tmp_path, None))["function"] == "price"
    file.write_text(file.read_text().replace("price(item)", "price(other)"))
    assert (await resolve(log, tmp_path, None))["function"] == "price"


async def test_no_execution_without_sandbox(tmp_path):
    with pytest.raises(ValueError):
        await resolve("tests/test_a.py:2: in test_a\nE   assert 1 == 2", tmp_path, None)
