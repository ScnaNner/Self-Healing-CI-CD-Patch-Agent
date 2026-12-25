"""Offline localization for failures in a package-defined public API.

Trace named options through one layer of local helpers. Select only a unique
internal module and scope corroborated by the visible failure. Never import
the project or use a reference revision.
"""

import ast
import re
from collections import defaultdict

from self_healing_agent.schemas.dto import source_path

from .exports import diagnose
from .log_sanitizer import clean
from .traceback_parser import FRAME, parse


def read_source(root, path):
    file = root / source_path(path)
    if file.resolve() != file or not file.is_file() or file.stat().st_size > 150000:
        raise ValueError("unsafe or missing module")
    return file.read_text()


def forwarded_module(tree, package, entry, options):
    definitions = defaultdict(list)
    imports = defaultdict(list)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            definitions[node.name].append(node)
        if (
            isinstance(node, ast.ImportFrom)
            and not node.level
            and (node.module or "").startswith(package + ".")
        ):
            for alias in node.names:
                imports[alias.asname or alias.name].append(node.module)
    if len(definitions[entry]) != 1 or imports[entry]:
        raise ValueError("ambiguous public function")
    targets = defaultdict(set)

    def visit(fn, depth):
        for call in ast.walk(fn):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                continue
            values = [*call.args, *(k.value for k in call.keywords)]
            if not any(isinstance(v, ast.Name) and v.id in options for v in values):
                continue
            name = call.func.id
            if len(imports[name]) + len(definitions[name]) != 1:
                continue
            if imports[name]:
                targets[imports[name][0]].add(name)
            elif depth:
                visit(definitions[name][0], depth - 1)

    visit(definitions[entry][0], 1)
    if not targets:
        raise ValueError("no forwarded options")
    best = max(map(len, targets.values()))
    winners = [module for module, names in targets.items() if len(names) == best]
    if len(winners) != 1:
        raise ValueError("ambiguous module")
    return winners[0]


def symptom_scope(source, message):
    # Use syntax markers in the failure, not names or line numbers from a fix.
    terms = set(re.findall(r"\b[a-z]+: [a-z]+\b", message.lower()))
    if re.search(r"@\w+", message):
        terms.add("decorator")
    lines = source.splitlines(True)
    candidates = []
    for node in ast.parse(source).body:
        if not isinstance(node, ast.FunctionDef):
            continue
        body = "".join(lines[node.lineno - 1 : node.end_lineno]).lower()
        # Prefer executable references over prose mentions.
        executable = ast.unparse(
            ast.Module(
                body=node.body[1:] if ast.get_docstring(node) else node.body,
                type_ignores=[],
            )
        ).lower()
        score = sum(
            (term in body) + 2 * (term.replace(": ", "_") in executable)
            for term in terms
        )
        if score:
            candidates.append((score, node))
    if not candidates:
        raise ValueError("no symptom match")
    best = max(score for score, _ in candidates)
    top = [fn for score, fn in candidates if score == best]
    # When a predicate and its caller both match, inspect the caller's
    # decision first. Independent equally ranked sites remain ambiguous.
    callees = {
        n.func.id
        for fn in top
        for n in ast.walk(fn)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id != fn.name
    }
    winners = [fn for fn in top if fn.name not in callees]
    if len(winners) != 1:
        raise ValueError("no unique symptom match")
    node = winners[0]
    # Include directly called local helper bodies for reasoning, never as edit targets.
    called = {
        n.func.id
        for n in ast.walk(node)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    helpers = [
        n
        for n in ast.parse(source).body
        if isinstance(n, ast.FunctionDef) and n.name in called
    ]
    helpers.sort(key=lambda n: abs(n.lineno - node.lineno))
    return node, "\n".join(
        "".join(lines[n.lineno - 1 : n.end_lineno]) for n in helpers
    )[:2200]


def locate(log, root):
    text = clean(log)
    assertions = re.findall(
        r"^>?[ \t]*(assert [a-zA-Z]\w*\.[a-zA-Z]\w*\(.*)$", text, re.M
    )
    if len(assertions) != 1:
        return diagnose(log, root)
    frames = FRAME.findall(text)
    # Only a matching package API frame justifies overriding the traceback.
    if frames:
        package, entry = assertions[0].split()[1].split("(")[0].split(".")
        if not any(
            path == f"src/{package}/__init__.py" and fn == entry
            for path, _, fn in frames
        ):
            return diagnose(log, root)
    try:
        stmt = ast.parse(assertions[0]).body[0].test
    except SyntaxError:
        return diagnose(log, root)
    call = stmt.left if isinstance(stmt, ast.Compare) else stmt
    if (
        not isinstance(call, ast.Call)
        or not isinstance(call.func, ast.Attribute)
        or not isinstance(call.func.value, ast.Name)
    ):
        return diagnose(log, root)
    package, entry = call.func.value.id, call.func.attr
    options = {kw.arg for kw in call.keywords if kw.arg}
    if not options:
        return diagnose(log, root)
    init = f"src/{package}/__init__.py"
    tree = ast.parse(read_source(root, init))
    if not any(isinstance(n, ast.FunctionDef) and n.name == entry for n in tree.body):
        return diagnose(log, root)
    if frames:
        trace = parse(log)
        exception, message = trace["exception"], trace["message"]
    else:
        if len(re.findall(r"^E +(AssertionError: )?assert ", text, re.M)) != 1:
            raise ValueError("ambiguous assertion")
        exception, message = "AssertionError", text[-900:]
    module = forwarded_module(tree, package, entry, options)
    path = source_path("src/" + module.replace(".", "/") + ".py")
    node, helpers = symptom_scope(read_source(root, path), message)
    return dict(
        path=path,
        line=node.lineno,
        function=node.name,
        exception=exception,
        message=message,
        assertion=assertions[0],
        location="inferred option flow",
        read_only_context=helpers,
    )


def visible_example(root, log):
    """Read a single visible pytest reproducer without executing test code."""
    frames = re.findall(
        r"^(tests/test_\w+\.py):(\d+): in (test_\w+)$", clean(log), re.M
    )
    if len(frames) != 1:
        return ""
    path, line, name = frames[0]
    file = root / path
    if file.resolve() != file or not file.is_file() or file.stat().st_size > 100000:
        return ""
    source = file.read_text()
    tests = [
        n
        for n in ast.parse(source).body
        if isinstance(n, ast.FunctionDef)
        and n.name == name
        and n.lineno <= int(line) <= n.end_lineno
    ]
    if len(tests) != 1:
        return ""
    fn = tests[0]
    for dec in fn.decorator_list:
        if not (
            isinstance(dec, ast.Call)
            and ast.unparse(dec.func) == "pytest.mark.parametrize"
            and len(dec.args) == 2
            and isinstance(dec.args[0], ast.Constant)
            and isinstance(dec.args[0].value, str)
            and isinstance(dec.args[1], ast.List)
        ):
            continue
        arg = dec.args[0].value.split(",")[0].strip()
        index = re.search(
            r"::" + re.escape(name) + r"\[" + re.escape(arg) + r"(\d{1,5})-", log
        )
        if index and int(index[1]) < len(dec.args[1].elts):
            row = dec.args[1].elts[int(index[1])]
            return clean(dec.args[0].value + " = " + ast.unparse(row))[:600]
    literals = [
        ast.unparse(n)
        for n in fn.body
        if isinstance(n, ast.Assign)
        and n.lineno < int(line)
        and isinstance(n.value, ast.Constant)
    ]
    return clean("\n".join(literals))[:1300]


def focus(context, code, function, observation):
    """An offline diagnostic can narrow a scope within the inferred file only."""
    matches = [
        n
        for n in ast.parse(code).body
        if isinstance(n, ast.FunctionDef) and n.name == function
    ]
    if len(matches) != 1:
        raise ValueError("unknown or ambiguous diagnostic function")
    context.pop("read_only_context", None)
    context.update(
        function=function,
        line=matches[0].lineno,
        location="guided within " + context["location"],
        diagnostic_observation=clean(observation)[:1200],
    )
