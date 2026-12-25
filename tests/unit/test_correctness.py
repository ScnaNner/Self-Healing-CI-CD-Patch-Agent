import pytest

from self_healing_agent.diagnostics.correctness import expand, proposals, reproducer


def test_protocol_from_visible_definition():
    src = """def lookup(pos):
    if isinstance(pos, int):
        return pos + 1
    return None
"""
    ctx = dict(scope=src, line=1, visible_reproducer="")
    assert not list(proposals(ctx, src))
    ctx["visible_reproducer"] = "class Offset:\n    def __index__(self): return 4"
    (plan,) = proposals(ctx, src)
    assert "range(pos).stop" in plan["replacement"]
    assert not plan["linked"]
    compile(
        expand(src, plan["original"], plan["replacement"], plan), "candidate", "exec"
    )


def test_recursive_dispatch_uses_local_bindings():
    src = """def recognized(t):
    return False

def encode(obj):
    k = type(obj)
    if recognized(k):
        return encode(obj)
    return walk(obj)

def walk(child):
    kind = type(child)
    if kind:
        return encode(child)
"""
    ctx = dict(scope=src.split("def walk")[0], line=4, visible_reproducer="")
    (edit,) = proposals(ctx, src)
    fixed = expand(src, edit["original"], edit["replacement"], edit)
    assert "or recognized(obj)" in fixed and "if recognized(child)" in fixed
    compile(fixed, "candidate", "exec")
    assert "if recognized(child)" not in expand(src, edit["original"], "    pass", edit)
    with pytest.raises(ValueError):
        expand(
            src + "    kind = type(child)\n",
            edit["original"],
            edit["replacement"],
            edit,
        )


def test_reproducer_does_not_include_other_tests(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_demo.py").write_text(
        "def helper():return 2\ndef test_one():assert helper()==1\ndef test_two():assert False"
    )
    msg = "tests/test_demo.py:2: in test_one"
    value = reproducer(tmp_path, msg)
    assert "def helper" in value and "test_two" not in value
    assert not reproducer(tmp_path, msg.replace("tests/", "../"))


def test_producer_inference():
    src = """def combine(values):
    parts=[]
    for raw in values:
        parsed = convert(raw)
        if parsed is not None:
            parts.append(parsed)
    return b"".join(parts)
"""
    ctx = dict(scope=src, line=7, visible_reproducer="")
    (variant,) = proposals(ctx, src)
    assert "isinstance(parsed, bytes)" in variant["replacement"]
    assert not list(proposals(ctx, src.replace("join(parts)", "join(other)")))


def test_numeric_probes_discard_expected_results():
    from self_healing_agent.diagnostics.correctness import numeric_neighbors

    example = "def test_step():\n    assert scale(10,11,mode=True) == 120"
    probes = numeric_neighbors(example)
    assert len(probes) == 4 and "scale(9, 11, mode=True)" in probes
    assert all("120" not in expr for expr in probes)
    assert not numeric_neighbors("invalid code")


def test_compound_conversion():
    src = """def read(k):
    if isinstance(k, int):
        return k
    if isinstance(k, slice):
        return k.start
"""
    ctx = dict(
        scope=src,
        line=1,
        visible_reproducer="class X:\n    def __index__(self): return 3",
    )
    (plan,) = proposals(ctx, src)
    assert "k.start, k.stop, k.step" in plan["replacement"]
    compile(
        expand(src, plan["original"], plan["replacement"], plan), "candidate", "exec"
    )


def test_neighborhood_checks():
    from self_healing_agent.diagnostics.correctness import (
        approach,
        growth,
        numeric_neighbors,
    )

    assert growth([3, 12, 55])
    assert not growth([3, 3, 3])
    assert not growth([1, 3])
    assert approach("f(8, tol=0.0)") == [
        "f(8, tol=0.1)",
        "f(8, tol=0.01)",
        "f(8, tol=0.001)",
    ]
    assert not numeric_neighbors("assert f(5, mode=other())==6")
    assert not numeric_neighbors("assert obj.f(1)==2")


def test_wider_block_preserves_verified_companion_only_for_same_patch():
    src = "flag = True\nif check(kind):\n    primary()\ncompanion()\n"
    edit = dict(
        original="if check(kind):",
        replacement="if check(kind) or check(obj):",
        linked=[("companion()", "updated()")],
    )
    old = src.split("companion()")[0]
    new = old.replace(edit["original"], edit["replacement"])
    assert expand(src, old, new, edit) == new + "updated()\n"
    assert expand(src, old, new.replace("True", "False"), edit).endswith(
        "companion()\n"
    )


def test_logarithm_candidate_requires_growth_and_singular_failure():
    src = """import math
def level(amount, unit, radix):
    exponent = math.log(amount / unit, radix)
    return exponent
"""
    ctx = dict(scope=src, line=3, visible_reproducer="", exception="ZeroDivisionError")
    assert not list(proposals(ctx, src))
    ctx["related_failures"] = [dict(divergent=True)]
    (plan,) = proposals(ctx, src)
    fixed = expand(src, plan["original"], plan["replacement"], plan)
    namespace = {}
    exec(compile(fixed, "level.py", "exec"), namespace)
    level = namespace["level"]
    assert level(9, 3, 3) == 1 and level(7, 7, 1) == 0
    with pytest.raises(ValueError):
        level(9, 3, 1)
    ctx["exception"] = "TypeError"
    assert not list(proposals(ctx, src))


def test_verified_probe_is_a_suggestion_and_requires_policy_approval(tmp_path):
    import asyncio
    from unittest.mock import AsyncMock

    from self_healing_agent.diagnostics.correctness import search

    src = """def collect(values):
    items = []
    for value in values:
        text = decode(value)
        if text is not None:
            items.append(text)
    return ''.join(items)
"""
    ctx = dict(scope=src, line=7, visible_reproducer="", path="src/collect.py")
    runner, policy, log = AsyncMock(), AsyncMock(), AsyncMock()
    policy.allow.return_value = False
    asyncio.run(search(ctx, tmp_path, src, runner, policy, log))
    runner.run.assert_not_awaited()
    assert "verified_edit" not in ctx
    policy.allow.return_value = True
    runner.run.return_value = dict(passed=False, tests=1)
    asyncio.run(search(ctx, tmp_path, src, runner, policy, log))
    assert "verified_edit" not in ctx
    runner.run.return_value = dict(passed=True, tests=1)
    asyncio.run(search(ctx, tmp_path, src, runner, policy, log))
    assert "isinstance(text, str)" in ctx["verified_edit"]["replacement"]
    assert log.await_args.kwargs["passed"]
    assert not list(tmp_path.iterdir())


def test_protocol_conversion_preserves_plain_indices_and_rejects_floats():
    src = """def select(values, pos):
    if isinstance(pos, int):
        return values[pos]
    if isinstance(pos, slice):
        return values[pos]
"""
    ctx = dict(
        scope=src,
        line=2,
        visible_reproducer="class Offset:\n    def __index__(self): return 2",
    )
    (plan,) = proposals(ctx, src)
    namespace = {}
    fixed = expand(src, plan["original"], plan["replacement"], plan)
    exec(compile(fixed, "select.py", "exec"), namespace)

    class Distance:
        def __index__(self):
            return 2

    select = namespace["select"]
    assert select("abcd", Distance()) == "c"
    assert select("abcd", slice(None, Distance())) == "ab"
    assert select("abcd", slice(None, None, -1)) == "dcba"
    assert select("abcd", -1) == "d"
    with pytest.raises(TypeError):
        select("abcd", 2.0)
