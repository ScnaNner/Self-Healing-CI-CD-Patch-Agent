"""Bounded candidate search using only the failing checkout and visible test."""

import ast
import re

from .log_sanitizer import clean
from .variants import variants


def reproducer(root, log):
    frames = re.findall(r"^(tests/test_\w+\.py):\d+: in (test_\w+)$", clean(log), re.M)
    if len(frames) != 1:
        return ""
    path, name = frames[0]
    file = root / path
    if file.resolve() != file or not file.is_file() or file.stat().st_size > 100000:
        return ""
    tree = ast.parse(file.read_text())
    functions = [
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name
    ]
    if len(functions) != 1:
        return ""
    fn = functions[0]
    used = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    support = [
        n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.ClassDef))
        and n.name in used
        and n is not fn
    ]
    return clean("\n".join(ast.unparse(n) for n in [fn, *support]))[:2400]


def calls(fn):
    return [
        n
        for n in ast.walk(fn)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    ]


def scopes(code, line):
    tree = ast.parse(code)
    candidates = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.lineno <= line <= n.end_lineno
    ]
    if not candidates:
        return None, {}
    fn = min(candidates, key=lambda n: n.end_lineno - n.lineno)
    names = {c.func.id for c in calls(fn)}
    direct = {
        n.name: n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n is not fn and n.name in names
    }
    return fn, direct


def normalize(fn, source, example):
    """Adapt objects implementing Python conversion protocols to existing typed dispatch."""
    adapters = {
        "__index__": ("int", "range({}).stop"),
        "__float__": ("float", "float({})"),
        "__bytes__": ("bytes", "bytes({})"),
    }
    for method, (kind, expr) in adapters.items():
        if f"def {method}(" not in example:
            continue
        for stmt in fn.body:
            if not isinstance(stmt, ast.If):
                continue
            test = stmt.test
            if not (
                isinstance(test, ast.Call)
                and ast.unparse(test.func) == "isinstance"
                and len(test.args) == 2
                and ast.unparse(test.args[1]) == kind
                and isinstance(test.args[0], ast.Name)
            ):
                continue
            arg = test.args[0].id
            if arg not in {a.arg for a in fn.args.args}:
                continue
            old = source[stmt.lineno - 1]
            pad = " " * stmt.col_offset
            guard = f"not isinstance({arg}, {kind})"
            if any(ast.unparse(n) == f"isinstance({arg}, slice)" for n in calls(fn)):
                guard = f"not isinstance({arg}, ({kind}, slice))"
            prefix = ""
            if kind == "int" and "slice" in guard:
                prefix = (
                    pad
                    + f"if isinstance({arg}, slice):\n"
                    + pad
                    + f"    {arg} = slice(*(None if part is None else range(part).stop for part in ({arg}.start, {arg}.stop, {arg}.step)))\n"
                )
            yield (
                old,
                prefix
                + pad
                + f"if {guard}:\n"
                + pad
                + "    "
                + f"{arg} = {expr.format(arg)}\n"
                + old,
                [],
            )


def classifications(fn):
    for n in ast.walk(fn):
        if (
            not isinstance(n, ast.Assign)
            or len(n.targets) != 1
            or not isinstance(n.targets[0], ast.Name)
        ):
            continue
        c = n.value
        if (
            isinstance(c, ast.Call)
            and ast.unparse(c.func) == "type"
            and len(c.args) == 1
            and isinstance(c.args[0], ast.Name)
        ):
            yield n, n.targets[0].id, c.args[0].id


def recursive_variants(fn, helpers, source):
    """Try the existing predicate on the input as well as its derived class.

    In mutually recursive traversal, reuse the helper's existing callback and
    argument bindings for the same predicate. Never synthesize new callees.
    """
    for binding, kind, value in classifications(fn):
        for branch in ast.walk(fn):
            if not isinstance(branch, ast.If):
                continue
            test = branch.test
            if not (
                isinstance(test, ast.Call)
                and isinstance(test.func, ast.Name)
                and test.func.id in helpers
                and len(test.args) == 1
                and ast.unparse(test.args[0]) == kind
            ):
                continue
            if not any(
                c.func.id == fn.name and c.args and ast.unparse(c.args[0]) == value
                for c in calls(branch.body[0])
            ):
                continue
            pred = test.func.id
            old = source[branch.lineno - 1]
            if ast.unparse(test) not in old:
                continue
            new = old.replace(
                ast.unparse(test), f"{ast.unparse(test)} or {pred}({value})", 1
            )
            edits = []
            for helper in helpers.values():
                if not helper.args.args:
                    continue
                arg = helper.args.args[0].arg
                callbacks = [
                    c
                    for c in calls(helper)
                    if c.func.id == fn.name and c.args and ast.unparse(c.args[0]) == arg
                ]
                if len(callbacks) != 1:
                    continue
                for assign, _, input_name in classifications(helper):
                    if (
                        input_name != arg
                        or assign
                        is not helper.body[1 if ast.get_docstring(helper) else 0]
                    ):
                        continue
                    anchor = source[assign.lineno - 1]
                    pad = " " * assign.col_offset
                    replacement = (
                        pad
                        + f"if {pred}({arg}):\n"
                        + pad
                        + "    return "
                        + ast.unparse(callbacks[0])
                        + "\n"
                        + anchor
                    )
                    edits.append((anchor, replacement))
            if branch.lineno < branch.end_lineno:
                suffix = "\n" + source[branch.lineno]
                old += suffix
                new += suffix
            yield old, new, edits


def logarithm_variants(fn, lines, context):
    """Test the finite extension log_b(1)=0 at b=1, only with growth evidence."""
    if context.get("exception") != "ZeroDivisionError" or not any(
        r.get("divergent") for r in context.get("related_failures", [])
    ):
        return
    for stmt in ast.walk(fn):
        if not (
            isinstance(stmt, ast.Assign)
            and stmt.lineno == stmt.end_lineno == context["line"]
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            continue
        old = lines[stmt.lineno - 1]
        for call in ast.walk(stmt.value):
            if not (
                isinstance(call, ast.Call)
                and ast.unparse(call.func) == "math.log"
                and len(call.args) == 2
                and not call.keywords
            ):
                continue
            value, base = call.args
            if not isinstance(base, ast.Name) or not all(
                isinstance(
                    n, (ast.Name, ast.Load, ast.BinOp, ast.operator, ast.Constant)
                )
                for n in ast.walk(value)
            ):
                continue
            # Use the original spelling to keep the edit local to the failing call.
            raw = old.encode()[call.col_offset : call.end_col_offset].decode()
            pad = " " * stmt.col_offset
            guard = (
                f"{pad}if {base.id} == 1 and ({ast.unparse(value)}) != 1:\n"
                f"{pad}    raise ValueError('undefined logarithm for base one')\n"
            )
            if old.count(raw) == 1:
                yield (
                    old,
                    guard + old.replace(raw, f"(0 if {base.id} == 1 else {raw})"),
                    [],
                )


def proposals(context, code):
    fn, helpers = scopes(code, context["line"])
    if not fn:
        return
    lines = code.splitlines()
    for old, new, extra in [
        *variants(context, fn, helpers, lines),
        *logarithm_variants(fn, lines, context),
        *normalize(fn, lines, context["visible_reproducer"]),
        *recursive_variants(fn, helpers, lines),
        *producer_variants(fn, lines, context["line"]),
    ]:
        if old not in context["scope"] or any(
            code.count(a) != 1 for a, _ in [(old, new), *extra]
        ):
            continue
        yield dict(original=old, replacement=new, linked=extra)


def expand(code, old, new, proposal):
    """Couple only an identical primary change, regardless of DTO context lines."""
    result = code.replace(old, new, 1)
    if proposal and result == code.replace(
        proposal["original"], proposal["replacement"], 1
    ):
        for anchor, replacement in proposal["linked"]:
            if result.count(anchor) != 1:
                raise ValueError("ambiguous linked edit")
            result = result.replace(anchor, replacement, 1)
    return result


async def search(context, root, code, runner, policy, log):
    from itertools import islice

    from self_healing_agent.guardrails.ast_security_filter import inspect_source
    from self_healing_agent.guardrails.opa_evaluator import changes

    for variant in islice(proposals(context, code), 4):
        candidate = expand(code, variant["original"], variant["replacement"], variant)
        if inspect_source(candidate, code):
            continue
        _, facts = changes(context["path"], code, candidate, 1.0)
        if not await policy.allow(facts):
            continue
        checks = await runner.run(root, context["path"], candidate)
        passed = checks["passed"]
        if passed and context.get("related_failures"):
            passed = not await neighborhood(context, root, candidate, runner, log)
        await log(
            "EXPRESSION_TRIAL",
            variant=variant,
            passed=passed,
            tests=checks["tests"],
        )
        if passed:
            context["verified_edit"] = variant
            break


def producer_variants(fn, lines, line):
    """Derive element types from literal sequence consumers and trace append sites."""
    for consumer in ast.walk(fn):
        if not (
            isinstance(consumer, ast.Call)
            and consumer.lineno == line
            and isinstance(consumer.func, ast.Attribute)
            and consumer.func.attr == "join"
            and isinstance(consumer.func.value, ast.Constant)
            and len(consumer.args) == 1
            and isinstance(consumer.args[0], ast.Name)
        ):
            continue
        kind = type(consumer.func.value.value).__name__
        if kind not in ("str", "bytes"):
            continue
        buffer = consumer.args[0].id
        for branch in ast.walk(fn):
            if not isinstance(branch, ast.If):
                continue
            cond = branch.test
            if not (
                isinstance(cond, ast.Compare)
                and isinstance(cond.left, ast.Name)
                and len(cond.ops) == 1
                and isinstance(cond.ops[0], ast.IsNot)
                and isinstance(cond.comparators[0], ast.Constant)
                and cond.comparators[0].value is None
            ):
                continue
            item = cond.left.id
            if not any(
                isinstance(c, ast.Call)
                and ast.unparse(c.func) == buffer + ".append"
                and len(c.args) == 1
                and ast.unparse(c.args[0]) == item
                for stmt in branch.body
                for c in ast.walk(stmt)
            ):
                continue
            start = branch.lineno - 1
            old = "\n".join(lines[max(start - 1, 0) : start + 1])
            new = old.replace(ast.unparse(cond), f"isinstance({item}, {kind})")
            if old != new:
                yield old, new, []


def numeric_neighbors(example):
    """Perturb one literal per probe. Never copy the original expected output."""
    try:
        tree = ast.parse(example)
    except SyntaxError:
        return []
    import copy

    for node in ast.walk(tree):
        if not isinstance(node, ast.Assert) or not isinstance(node.test, ast.Compare):
            continue
        call = node.test.left
        if (
            not isinstance(call, ast.Call)
            or not isinstance(call.func, ast.Name)
            or any(
                not isinstance(v, ast.Constant)
                for v in [*call.args, *(k.value for k in call.keywords)]
            )
        ):
            continue
        variants = []
        for i, value in enumerate(call.args):
            if not isinstance(value, ast.Constant) or type(value.value) not in (
                int,
                float,
            ):
                continue
            for step in (1, -1):
                other = copy.deepcopy(call)
                other.args[i] = ast.Constant(value.value + step)
                variants.append(ast.unparse(other))
        return variants[:6]
    return []


async def neighborhood(context, root, code, runner, log):
    """Run numeric counterexamples separately from both pinned suites."""
    import tempfile
    from pathlib import Path

    from self_healing_agent.sandbox.docker_runner import DockerRunner, stage

    if context["exception"] not in {
        "ZeroDivisionError",
        "OverflowError",
    } or not isinstance(runner, DockerRunner):
        return []
    calls_to_try = numeric_neighbors(context["visible_reproducer"])
    if not calls_to_try:
        return []
    files = list((root / "tests").glob("test_*.py"))
    if len(files) != 1:
        return []
    src = files[0].read_text()
    names = {
        alias.asname or alias.name
        for n in ast.parse(src).body
        if isinstance(n, ast.ImportFrom)
        for alias in n.names
    }
    calls_to_try = [
        s
        for s in calls_to_try
        if s.split("(")[0] in names
        and all(
            isinstance(a, ast.Constant) for a in ast.parse(s, mode="eval").body.args
        )
    ]
    if not calls_to_try:
        return []
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp).resolve()
        stage(root, dest)
        f = dest / "tests" / files[0].name
        f.chmod(0o600)
        tests = []
        expected = {
            r["call"] for r in context.get("related_failures", []) if r.get("divergent")
        }
        for i, expr in enumerate(calls_to_try):
            samples = approach(expr) if "related_failures" not in context else []
            tests.append(f"\ndef test_nearby_{i}():\n")
            if samples:
                tests.append(
                    f"    try:\n        print('SAMPLE_{i}', [len(x) for x in ({', '.join(samples)})])\n    except Exception:\n        pass\n"
                )
            if expr in expected:
                tests.append(
                    f"    try:\n        {expr}\n    except ValueError:\n        return\n    raise AssertionError('No domain error for rapidly growing output')\n"
                )
            else:
                tests.append(
                    f"    try:\n        {expr}\n    except (ValueError, TypeError, IndexError):\n        pass\n"
                )
        f.write_text(src + "\n" + "".join(tests))
        probe = DockerRunner(client=runner.client, evidence=dest / "evidence")
        probe.image = runner.image
        result = await probe.run(dest, context["path"], code)
        from defusedxml import ElementTree

        xml = ElementTree.parse(dest / "evidence/report.xml")
        output = (dest / "evidence/pytest.log").read_text(errors="replace")
        failed = []
        for i, expr in enumerate(calls_to_try):
            test = xml.find(f".//testcase[@name='test_nearby_{i}']")
            if (
                test is None
                or test.find("skipped") is not None
                or test.find("error") is not None
            ):
                raise ValueError("Incomplete generated probe")
            fail = test.find("failure")
            if fail is None:
                continue
            record = dict(call=expr, error=clean(fail.attrib.get("message", ""))[:170])
            sample = re.search(rf"^SAMPLE_{i} \[(\d+), (\d+), (\d+)\]$", output, re.M)
            if sample:
                sizes = list(map(int, sample.groups()))
                record.update(
                    nearby_calls=approach(expr),
                    sizes=sizes,
                    divergent=growth(sizes) and "raise ValueError" in context["scope"],
                )
            failed.append(record)
        await log(
            "NEIGHBOR_CHECK", calls=calls_to_try, failures=failed, tests=result["tests"]
        )
        return failed


def approach(expr):
    """Sample one numeric keyword along a geometric sequence approaching its failing value."""
    call = ast.parse(expr, mode="eval").body
    for arg in call.keywords:
        if isinstance(arg.value, ast.Constant) and type(arg.value.value) in (
            int,
            float,
        ):
            value = arg.value.value
            result = []
            for epsilon in (0.1, 0.01, 0.001):
                arg.value = ast.Constant(value + epsilon)
                result.append(ast.unparse(call))
            return result
    return []


def growth(samples):
    return (
        len(samples) == 3
        and samples[0] > 0
        and all(b >= 3 * a for a, b in zip(samples, samples[1:]))
    )
