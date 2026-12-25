"""Offline-only localization using the visible failure and the failing revision."""

import ast
import json
import re
import tempfile
from pathlib import Path

from .log_sanitizer import clean
from .repository import locate, read_source
from .traceback_parser import FRAME


def function_at(code, line, name):
    nodes = [
        n
        for n in ast.walk(ast.parse(code))
        if isinstance(n, ast.FunctionDef)
        and n.name == name
        and n.lineno <= line <= n.end_lineno
    ]
    return nodes[0] if len(nodes) == 1 else None


def upstream(context, root, log):
    """Follow a forwarded null or a collection element back to its producer."""
    frames = FRAME.findall(clean(log))
    if context["location"] != "traceback" or len(frames) < 2:
        return context
    kind = context["exception"]
    if kind == "TypeError" and "NoneType" in context["message"]:
        for (path, number, name), (_, _, callee) in reversed(
            list(zip(frames, frames[1:]))
        ):
            line = int(number)
            fn = function_at(read_source(root, path), line, name)
            if not fn:
                break
            calls = [
                n
                for n in ast.walk(fn)
                if isinstance(n, ast.Call)
                and n.lineno <= line <= n.end_lineno
                and isinstance(n.func, (ast.Name, ast.Attribute))
                and ast.unparse(n.func).split(".")[-1] == callee
            ]
            if len(calls) != 1 or len(calls[0].args) != 1 or calls[0].keywords:
                break
            arg = calls[0].args[0]
            if isinstance(arg, ast.Subscript):
                return dict(
                    context,
                    path=path,
                    line=line,
                    function=name,
                    location="indexed argument",
                )
            if not isinstance(arg, ast.Name) or arg.id not in {
                a.arg for a in fn.args.args
            }:
                break
    if kind != "AttributeError" or "has no attribute" not in context["message"]:
        return context
    leaf = function_at(
        read_source(root, context["path"]), context["line"], context["function"]
    )
    if (
        not leaf
        or not leaf.args.args
        or not any(
            isinstance(n, ast.Attribute)
            and isinstance(n.value, ast.Name)
            and n.value.id == leaf.args.args[0].arg
            and n.lineno == context["line"]
            and repr(n.attr) in context["message"]
            for n in ast.walk(leaf)
        )
    ):
        return context
    # Require Class(...).method(...) and an element passed from a field of that class.
    path, number, name = frames[-2]
    if not context["assertion"]:
        return context
    stmt = ast.parse(context["assertion"]).body[0]
    if not isinstance(stmt, ast.Assert):
        return context
    expr = stmt.test
    if isinstance(expr, ast.Compare):
        expr = expr.left
    if not (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr == name
        and isinstance(expr.func.value, ast.Call)
        and isinstance(expr.func.value.func, ast.Name)
    ):
        return context
    tree = ast.parse(read_source(root, path))
    classes = [
        c
        for c in tree.body
        if isinstance(c, ast.ClassDef) and c.name == expr.func.value.func.id
    ]
    if len(classes) != 1:
        return context
    methods = [m for m in classes[0].body if isinstance(m, ast.FunctionDef)]
    init = [m for m in methods if m.name == "__init__"]
    if len(init) != 1:
        return context
    line = int(number)
    fields = set()
    for method in methods:
        if method.name != name:
            continue
        for loop in ast.walk(method):
            if not (
                isinstance(loop, ast.For)
                and loop.lineno <= line <= loop.end_lineno
                and isinstance(loop.target, ast.Name)
                and isinstance(loop.iter, ast.Attribute)
                and isinstance(loop.iter.value, ast.Name)
                and loop.iter.value.id == "self"
            ):
                continue
            for call in ast.walk(loop):
                if (
                    isinstance(call, ast.Call)
                    and call.lineno == line
                    and isinstance(call.func, ast.Name)
                    and call.func.id == frames[-1][2]
                    and call.args
                    and isinstance(call.args[0], ast.Name)
                    and call.args[0].id == loop.target.id
                ):
                    fields.add(loop.iter.attr)
    writes = [
        n
        for n in ast.walk(init[0])
        if isinstance(n, ast.Attribute)
        and isinstance(n.ctx, ast.Store)
        and isinstance(n.value, ast.Name)
        and n.value.id == "self"
        and n.attr in fields
    ]
    if len(fields) == 1 and writes:
        return dict(
            context,
            path=path,
            line=writes[0].lineno,
            function="__init__",
            location="collection initializer",
            observed_field=writes[0].attr,
        )
    return context


# Appended only to a disposable test copy. Keep the last direct child of
# each call and follow identical return values through forwarding wrappers.
_OBSERVER = """
def _observe_result(thunk):
    import sys, json
    children = {}
    def observe(frame, event, value):
        if event != 'return' or not frame.f_code.co_filename.startswith('/work/src/'):
            return
        child = children.pop(frame, None)
        if frame.f_back is None or len(children) > 128:
            return
        chain = [(frame.f_code.co_filename[6:], frame.f_lineno, frame.f_code.co_name, child[1] if child else None)]
        if child and child[0] is value:
            chain.extend(child[2][:15])
        children[frame.f_back] = (value, frame.f_back.f_lineno, chain)
    sys.setprofile(observe)
    try:
        result = thunk()
    finally:
        sys.setprofile(None)
    row = next((v for f,v in children.items() if f.f_code is thunk.__code__), None)
    if row and row[0] is result:
        print('RETURN_CHAIN ' + json.dumps(row[2]))
    return result
"""


def instrument_assertion(source, line, name):
    functions = [
        f
        for f in ast.parse(source).body
        if isinstance(f, ast.FunctionDef)
        and f.name == name
        and f.lineno <= line <= f.end_lineno
    ]
    if len(functions) != 1:
        raise ValueError("ambiguous test")
    nodes = [
        a for a in functions[0].body if isinstance(a, ast.Assert) and a.lineno == line
    ]
    if len(nodes) != 1 or not isinstance(nodes[0].test, ast.Compare):
        raise ValueError("expected one assertion comparison")
    expr = nodes[0].test.left
    if not isinstance(expr, ast.Call) or expr.end_lineno != line:
        raise ValueError("expected a single line call")
    lines = source.splitlines(True)
    raw = lines[line - 1].encode()
    lines[line - 1] = (
        raw[: expr.col_offset]
        + b"_observe_result(lambda: "
        + raw[expr.col_offset : expr.end_col_offset]
        + b")"
        + raw[expr.end_col_offset :]
    ).decode()
    return "".join(lines) + "\n" + _OBSERVER, ast.unparse(nodes[0])


def forwards(fn, line, site):
    for node in ast.walk(fn):
        if (
            not isinstance(node, ast.Return)
            or not node.lineno <= line <= node.end_lineno
        ):
            continue
        if isinstance(node.value, ast.Call):
            return node.value.lineno <= site <= node.value.end_lineno
        if isinstance(node.value, ast.Name):
            return any(
                isinstance(a, ast.Assign)
                and len(a.targets) == 1
                and isinstance(a.targets[0], ast.Name)
                and a.targets[0].id == node.value.id
                and isinstance(a.value, ast.Call)
                and a.lineno <= site <= a.end_lineno
                and a.end_lineno + 1 == node.lineno
                for a in ast.walk(fn)
            )
    return False


def resolve_chain(root, output):
    rows = re.findall(r"^RETURN_CHAIN (.{1,4096})$", output, re.M)
    if len(rows) != 1:
        raise ValueError("ambiguous result trace")
    chain = json.loads(rows[0])
    if not isinstance(chain, list) or not 1 <= len(chain) <= 16:
        raise ValueError("invalid result trace")
    selected = None
    for row in chain:
        if not isinstance(row, list) or len(row) != 4:
            raise ValueError("invalid return frame")
        path, line, name, site = row
        if not (isinstance(path, str) and type(line) is int and isinstance(name, str)):
            raise ValueError("invalid return site")
        fn = function_at(read_source(root, path), line, name)
        if not fn:
            raise ValueError("unknown return scope")
        selected = dict(path=path, line=line, function=name)
        # Equal small integers and booleans can share identity by accident.
        if type(site) is not int or not forwards(fn, line, site):
            break
    return selected


async def resolve(log, root, runner):
    try:
        context = locate(log, root)
    except ValueError:
        from self_healing_agent.sandbox.docker_runner import DockerRunner

        text = clean(log)
        tests = re.findall(r"^(tests/test_\w+\.py):(\d+): in (test_\w+)$", text, re.M)
        errors = re.findall(r"^E +(?:AssertionError: )?assert (.+)$", text, re.M)
        if (
            not isinstance(runner, DockerRunner)
            or FRAME.search(text)
            or len(tests) != 1
            or len(errors) != 1
        ):
            raise
        path, number, name = tests[0]
        file = root / path
        if file.resolve() != file or not file.is_file() or file.stat().st_size > 100000:
            raise ValueError("unsafe test")
        source, assertion = instrument_assertion(file.read_text(), int(number), name)
        with tempfile.TemporaryDirectory() as d:
            probe = DockerRunner(client=runner.client, evidence=Path(d))
            probe.image = runner.image
            result = await probe.run(root, path, source)
            output = (Path(d) / "pytest.log").read_text(errors="replace")
        if (
            result["sandbox_exit_code"] != 1
            or result["failed_or_skipped"] != 1
            or errors[0] not in clean(output)
        ):
            raise ValueError("failure changed under tracing")
        return dict(
            resolve_chain(root, output),
            location="observed return",
            exception="AssertionError",
            message=text[-900:],
            assertion=assertion,
        )
    try:
        return upstream(context, root, log)
    except (ValueError, SyntaxError):
        return context
