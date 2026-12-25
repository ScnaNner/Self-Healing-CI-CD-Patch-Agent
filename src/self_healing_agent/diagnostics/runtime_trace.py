"""Inspect structured arguments of transformation functions in a disposable sandbox."""

import ast
import json
import tempfile
from pathlib import Path

from .log_sanitizer import clean

# Only the temporary diagnostic copy includes this observer.
OBSERVER = """
def _repair_snapshot(line, obj):
    try:
        import json
        if not hasattr(obj, "children") or not obj.children:
            return
        left = getattr(obj, "prev_sibling", None)
        def identify(value):
            for key, item in _repair_symbols:
                if isinstance(item,int) and item==getattr(value,"type",None):
                    return key
            return None
        print("TRACE_ARG " + json.dumps(dict(line=line, symbols=[identify(obj.children[0]),identify(left)], text=str(obj)[:140],
            left=str(left)[-90:] if left is not None else "",
            children=[str(c)[:80] for c in obj.children[:4]])))
    except Exception:
        pass
"""


def instrument(code):
    lines = code.splitlines(True)
    sites = {}
    for fn in ast.parse(code).body:
        if not isinstance(fn, ast.FunctionDef) or not fn.args.args or fn.decorator_list:
            continue
        # Restrict to transformations that mutate state or invoke methods.
        if not any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            for n in ast.walk(fn)
        ):
            continue
        arg = fn.args.args[0].arg
        first = fn.body[1:] if ast.get_docstring(fn) else fn.body
        if not first or first[0].lineno == fn.lineno:
            continue
        start = first[0]
        sites[fn.lineno] = fn.name
        lines[start.lineno - 1] = (
            " " * start.col_offset
            + f"_repair_snapshot({fn.lineno}, {arg})\n"
            + lines[start.lineno - 1]
        )
    # Use only constants occurring in comparisons against a type tag.
    symbols = set()
    for n in ast.walk(ast.parse(code)):
        if (
            isinstance(n, ast.Compare)
            and isinstance(n.left, ast.Attribute)
            and n.left.attr == "type"
        ):
            for expr in n.comparators:
                for term in ast.walk(expr):
                    if (
                        isinstance(term, ast.Name)
                        and term.id.isupper()
                        or isinstance(term, ast.Attribute)
                        and isinstance(term.value, ast.Name)
                    ):
                        symbols.add(ast.unparse(term))
    bindings = ",".join(f"({s!r},{s})" for s in sorted(symbols))
    return "".join(lines) + "\n" + OBSERVER + f"\n_repair_symbols=[{bindings}]\n", sites


def rank(output, sites, message):
    evidence = {}
    for line in output.splitlines():
        if not line.startswith("TRACE_ARG ") or len(line) > 2500:
            continue
        try:
            row = json.loads(line[10:])
            site = row["line"]
            if site not in sites:
                continue
            text = row["text"].strip()
            left = row["left"].strip()
            hit = len(text) >= 5 and text in message
            neighbor = any(
                len(s.strip()) >= 6 and left.endswith(s.strip())
                for s in message.splitlines()
                if s.strip()
            )
            if not (hit or neighbor):
                continue
            score = len(text) if hit else 1
            if score > evidence.get(site, (0, None))[0]:
                evidence[site] = (score, clean(line[10:]))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    if not evidence:
        return None
    best = max(v[0] for v in evidence.values())
    winners = [k for k, v in evidence.items() if v[0] == best]
    if len(winners) != 1:
        return None
    site = winners[0]
    return site, sites[site], evidence[site][1]


async def refine(context, root, code, runner):
    from self_healing_agent.sandbox.docker_runner import DockerRunner

    if context["location"] != "inferred option flow":
        return await values(context, root, code, runner)
    if not isinstance(runner, DockerRunner):
        return
    traced, sites = instrument(code)
    with tempfile.TemporaryDirectory() as d:
        probe = DockerRunner(client=runner.client, evidence=Path(d))
        probe.image = runner.image
        result = await probe.run(root, context["path"], traced)
        output = (Path(d) / "pytest.log").read_text(errors="replace")
    if result["sandbox_exit_code"] != 1:
        return
    match = rank(output, sites, context["message"])
    if match:
        line, name, record = match
        context.pop("read_only_context", None)
        context.update(
            line=line,
            function=name,
            location="runtime argument match",
            observed_argument=record,
        )
        await experiments(context, root, code, runner, record)


def guard_experiments(code, line):
    """Derive bounded branch probes from existing discriminators, without literal input values."""
    tree = ast.parse(code)
    fn = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.lineno == line
    )
    if not isinstance(fn.returns, ast.Constant) or fn.returns.value is not None:
        return
    arg = fn.args.args[0].arg
    anchor = fn.body[1 if ast.get_docstring(fn) else 0]
    if anchor.col_offset != 4:
        return
    lines = code.splitlines(True)
    for field in ("children[0]", "prev_sibling"):
        seq = field.split("[")[0]
        prefix = f"{arg}.{seq}"
        expr = f"{arg}.{field}.type"
        yield lambda symbol, expr=expr, prefix=prefix: (
            f"{prefix} and {expr} == {symbol}",
            "".join(lines[: anchor.lineno - 1])
            + f"    if {prefix} and {expr} == {symbol}:\n        return\n"
            + "".join(lines[anchor.lineno - 1 :]),
        )


async def experiments(context, root, code, runner, record):
    row = json.loads(record)
    # Only consider symbolic constants already referenced by this module.
    symbols = {
        ast.unparse(n)
        for n in ast.walk(ast.parse(code))
        if isinstance(n, ast.Name)
        and n.id.isupper()
        or isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and isinstance(n.ctx, ast.Load)
    }
    for make, symbol in zip(
        guard_experiments(code, context["line"]), row.get("symbols", [])
    ):
        if not isinstance(symbol, str) or symbol not in symbols:
            continue
        predicate, variant = make(symbol)
        outcome = await runner.run(root, context["path"], variant)
        context.setdefault("branch_probes", []).append(
            dict(
                condition=predicate,
                operation="early return before any mutation",
                tests=outcome["tests"],
                passed=outcome["passed"],
            )
        )
        if outcome["passed"]:
            break


async def values(context, root, code, runner):
    """Expose scalar dataflow of a failing visible test, excluding string values."""
    from self_healing_agent.sandbox.docker_runner import DockerRunner

    if not isinstance(runner, DockerRunner):
        return
    lines = code.splitlines(True)
    from itertools import islice

    seen = set()
    for line, original, converted, variant in islice(
        display_variants(code, context["line"]), 4
    ):
        if variant in seen:
            continue
        seen.add(variant)
        outcome = await runner.run(root, context["path"], variant)
        if outcome["passed"]:
            context["line"] = line
            context["expression_probe"] = dict(
                line=line,
                original=original,
                replacement=converted,
                source=code.splitlines()[line - 1],
                passed=True,
                tests=outcome["tests"],
            )
            return
    changed = False
    for fn in ast.parse(code).body:
        if not isinstance(fn, ast.FunctionDef) or fn.lineno != context["line"]:
            continue
        for n in ast.walk(fn):
            if not isinstance(n, (ast.Assign, ast.AnnAssign)):
                continue
            target = n.targets[0] if isinstance(n, ast.Assign) else n.target
            if not isinstance(target, ast.Name) or not lines[n.lineno - 1].startswith(
                " " * n.col_offset
            ):
                continue
            name = target.id
            if any(
                word in name.lower() for word in ("password", "secret", "key", "token")
            ):
                continue
            lines[n.end_lineno - 1] += (
                "\n"
                + " " * n.col_offset
                + f"if type({name}) in (int,float): print('TRACE_NUMBER {name}', {name})\n"
            )
            changed = True
    if not changed:
        return
    with tempfile.TemporaryDirectory() as d:
        probe = DockerRunner(client=runner.client, evidence=Path(d))
        probe.image = runner.image
        result = await probe.run(root, context["path"], "".join(lines))
        output = (Path(d) / "pytest.log").read_text(errors="replace")
    if result["sandbox_exit_code"] == 1:
        context["numeric_trace"] = [
            clean(line[13:])[:80]
            for line in output.splitlines()
            if line.startswith("TRACE_NUMBER ")
        ][-15:]
        for info, variant in islice(
            index_probes(code, context["line"], context["numeric_trace"]), 4
        ):
            outcome = await runner.run(root, context["path"], variant)
            if outcome["passed"]:
                context["branch_probes"] = [
                    dict(info, passed=True, tests=outcome["tests"])
                ]
                break


def display_variants(code, line):
    """Reuse existing conversions for the same expression in sibling f-strings."""
    for fn in ast.parse(code).body:
        if not isinstance(fn, ast.FunctionDef) or fn.lineno != line:
            continue
        fields = [n.value for n in ast.walk(fn) if isinstance(n, ast.FormattedValue)]
        for field in fields:
            if not isinstance(field, ast.Name):
                continue
            for wrapped in fields:
                if not (
                    isinstance(wrapped, ast.Call)
                    and isinstance(wrapped.func, ast.Name)
                    and wrapped.func.id in {"str", "int", "float", "repr"}
                    and len(wrapped.args) == 1
                    and not wrapped.keywords
                    and ast.dump(wrapped.args[0]) == ast.dump(field)
                ):
                    continue
                lines = code.splitlines(True)
                raw = lines[field.lineno - 1].encode()
                expr = ast.unparse(wrapped)
                lines[field.lineno - 1] = (
                    raw[: field.col_offset]
                    + expr.encode()
                    + raw[field.end_col_offset :]
                ).decode()
                yield field.lineno, field.id, expr, "".join(lines)


def index_probes(code, line, trace):
    """Search neighboring sequence indices when formatted output hits a computed limit."""
    import re

    numbers = {
        name: float(value)
        for name, value in re.findall(
            r"^(\w+) (-?\d+(?:\.\d+)?)$", "\n".join(trace), re.M
        )
    }
    for fn in ast.parse(code).body:
        if not isinstance(fn, ast.FunctionDef) or fn.lineno != line:
            continue
        bounds = {}
        for stmt in fn.body:
            if (
                not isinstance(stmt, ast.Assign)
                or len(stmt.targets) != 1
                or not isinstance(stmt.targets[0], ast.Name)
            ):
                continue
            for call in ast.walk(stmt.value):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "len"
                    and len(call.args) == 1
                    and isinstance(call.args[0], ast.Name)
                ):
                    bounds[stmt.targets[0].id] = (call.args[0].id, stmt.end_lineno)
        for n in ast.walk(fn):
            if (
                not isinstance(n, ast.BinOp)
                or not isinstance(n.op, ast.Mod)
                or not isinstance(n.left, ast.Name)
            ):
                continue
            if any(
                not isinstance(
                    a,
                    (
                        ast.Name,
                        ast.Load,
                        ast.BinOp,
                        ast.Div,
                        ast.Mult,
                        ast.Pow,
                        ast.Add,
                        ast.Sub,
                        ast.Constant,
                    ),
                )
                for a in ast.walk(n.right)
            ):
                continue
            names = {a.id for a in ast.walk(n.right) if isinstance(a, ast.Name)}
            for var in sorted(names & bounds.keys()):
                seq, end = bounds[var]
                if not any(
                    isinstance(a, ast.Subscript)
                    and isinstance(a.value, ast.Name)
                    and a.value.id == seq
                    and any(
                        isinstance(z, ast.Name) and z.id == var
                        for z in ast.walk(a.slice)
                    )
                    for a in ast.walk(fn)
                ):
                    continue
                for limit in sorted(names - {var}):
                    if numbers.get(limit, 0) <= 1 or end >= n.lineno:
                        continue
                    rendered = ast.unparse(n)
                    for op, delta, bound in [
                        (">=", "+=", f"{var} < len({seq})"),
                        ("<", "-=", f"{var} > 1"),
                    ]:
                        test = f"{bound} and abs(float({rendered})) {op} {limit}"
                        lines = code.splitlines(True)
                        action = f"{var} {delta} 1"
                        lines.insert(end, f"    if {test}:\n        {action}\n")
                        yield (
                            dict(
                                condition=test,
                                operation=action,
                                after=lines[end - 1].strip(),
                            ),
                            "".join(lines),
                        )
