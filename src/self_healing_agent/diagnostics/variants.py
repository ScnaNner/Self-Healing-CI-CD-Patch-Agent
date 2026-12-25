"""Conservative source-to-source proposals. No repository or fixture identifiers."""

import ast
from collections import defaultdict


def conversions(fn, lines):
    """Transfer an existing mapped constructor to the raw branch for a shared field."""
    adapters = defaultdict(set)
    plain = []
    for stmt in ast.walk(fn):
        if isinstance(stmt, ast.AnnAssign):
            target = stmt.target
        elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
        else:
            continue
        call = stmt.value
        if not (
            isinstance(target, ast.Attribute)
            and isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id in {"tuple", "list", "set", "frozenset"}
            and len(call.args) == 1
            and not call.keywords
        ):
            continue
        key = (ast.unparse(target), call.func.id)
        arg = call.args[0]
        if (
            isinstance(arg, ast.Call)
            and ast.unparse(arg.func) == "map"
            and len(arg.args) == 2
            and isinstance(arg.args[0], ast.Name)
            and arg.args[0].id[:1].isupper()
        ):
            adapters[key].add(arg.args[0].id)
        elif (
            isinstance(arg, ast.Name)
            and arg.id in {a.arg for a in fn.args.args}
            and call.lineno == call.end_lineno
        ):
            plain.append((key, call, arg.id))
    for key, call, arg in plain:
        if len(adapters[key]) != 1:
            continue
        kind = next(iter(adapters[key]))
        old = lines[call.lineno - 1]
        expr = ast.unparse(call)
        if old.count(expr) != 1:
            continue
        new = f"{key[1]}({kind}(item) if isinstance(item, str) else item for item in {arg})"
        yield old, old.replace(expr, new), []


def nullable(fn, lines, line):
    """Retain unconditional cleanup for a present key even when its value is null."""
    for branch in ast.walk(fn):
        if not isinstance(branch, ast.If) or len(branch.body) < 2:
            continue
        cond = branch.test
        end = branch.body[-1]
        if not (
            isinstance(cond, ast.Compare)
            and len(cond.ops) == 1
            and isinstance(cond.ops[0], ast.In)
            and isinstance(cond.left, ast.Constant)
            and isinstance(end, ast.Delete)
            and len(end.targets) == 1
            and isinstance(end.targets[0], ast.Subscript)
            and branch.body[0].lineno <= line < end.lineno
        ):
            continue
        access = ast.unparse(end.targets[0])
        if (
            access != f"{ast.unparse(cond.comparators[0])}[{ast.unparse(cond.left)}]"
            or not any(
                isinstance(n, ast.Subscript)
                and ast.unparse(n) == access
                and n.lineno == line
                for n in ast.walk(branch)
            )
        ):
            continue
        body = lines[branch.body[0].lineno - 1 : branch.body[-2].end_lineno]
        pad = " " * branch.body[0].col_offset
        yield (
            "\n".join(body),
            "\n".join(
                [
                    pad + f"if {access} is not None:",
                    *("    " + s if s else s for s in body),
                ]
            ),
            [],
        )


def categories(fn, helpers, lines):
    """Preserve a symmetric type distinction already made by a comparator's helper."""
    for node in ast.walk(fn):
        if not (
            isinstance(node, ast.Return)
            and node.lineno == node.end_lineno
            and isinstance(node.value, ast.Compare)
            and len(node.value.ops) == 1
            and isinstance(node.value.ops[0], ast.Eq)
        ):
            continue
        a, b = node.value.left, node.value.comparators[0]
        if not (isinstance(a, ast.Name) and isinstance(b, ast.Name) and a.id != b.id):
            continue
        for call in ast.walk(fn):
            if not (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id in helpers
                and [ast.unparse(arg) for arg in call.args] == [a.id, b.id]
            ):
                continue
            helper = helpers[call.func.id]
            params = [p.arg for p in helper.args.args]
            if len(params) != 2:
                continue
            checks = defaultdict(set)
            for test in ast.walk(helper):
                if (
                    isinstance(test, ast.Call)
                    and ast.unparse(test.func) == "isinstance"
                    and len(test.args) == 2
                    and isinstance(test.args[1], ast.Name)
                ):
                    checks[test.args[1].id].add(ast.unparse(test.args[0]))
            for kind, targets in checks.items():
                if targets != set(params) or kind not in {"bool", "str", "bytes"}:
                    continue
                old = lines[node.lineno - 1]
                expr = ast.unparse(node.value)
                guard = f"isinstance({a.id}, {kind}) == isinstance({b.id}, {kind})"
                if old.strip() == "return " + expr:
                    yield old, old.replace(expr, f"({guard}) and {expr}"), []


def variants(context, fn, helpers, lines):
    if context.get("exception") == "AttributeError":
        yield from conversions(fn, lines)
    elif context.get("exception") == "TypeError" and "NoneType" in context.get(
        "message", ""
    ):
        yield from nullable(fn, lines, context["line"])
    elif context.get("exception") == "AssertionError":
        yield from categories(fn, helpers, lines)
        if context.get("location") == "observed return":
            yield from token_boundaries(fn, lines, context["line"])


def token_boundaries(fn, lines, observed):
    """Try lookahead on early exits from a whitespace token stream.

    A following lowercase initial is evidence of continuation. Retain the
    original decision at the end and for other initials. This is a heuristic.
    """
    streams = {
        stmt.targets[0].id
        for stmt in ast.walk(fn)
        if isinstance(stmt, ast.Assign)
        and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name)
        and isinstance(stmt.value, ast.Call)
        and not stmt.value.args
        and not stmt.value.keywords
        and isinstance(stmt.value.func, ast.Attribute)
        and stmt.value.func.attr == "split"
    }
    for loop in ast.walk(fn):
        if not (
            isinstance(loop, ast.For)
            and isinstance(loop.target, ast.Tuple)
            and len(loop.target.elts) == 2
            and all(isinstance(a, ast.Name) for a in loop.target.elts)
            and isinstance(loop.iter, ast.Call)
            and ast.unparse(loop.iter.func) == "enumerate"
            and not loop.iter.keywords
            and len(loop.iter.args) == 1
            and isinstance(loop.iter.args[0], ast.Name)
            and loop.iter.args[0].id in streams
        ):
            continue
        stream = loop.iter.args[0].id
        idx, token = (a.id for a in loop.target.elts)
        for branch in loop.body:
            if not (
                isinstance(branch, ast.If)
                and not branch.orelse
                and len(branch.body) == 1
                and isinstance(branch.body[0], ast.Return)
                and branch.body[0].lineno == observed
            ):
                continue
            cond = branch.test
            if not (
                isinstance(cond, ast.Compare)
                and len(cond.ops) == 1
                and isinstance(cond.ops[0], ast.Eq)
                and ast.unparse(cond.left) == f"{token}[-1]"
                and isinstance(cond.comparators[0], ast.Constant)
                and isinstance(cond.comparators[0].value, str)
                and len(cond.comparators[0].value) == 1
                and not cond.comparators[0].value.isalnum()
                and cond.lineno == cond.end_lineno == branch.lineno
            ):
                continue
            old = lines[branch.lineno - 1]
            guard = (
                f"({idx} + 1 >= len({stream}) or not {stream}[{idx} + 1][:1].islower())"
            )
            if old.lstrip().startswith("if ") and ":" in old:
                pos = cond.end_col_offset
                raw = old.encode()
                yield old, raw[:pos].decode() + " and " + guard + raw[pos:].decode(), []
