"""Resolve a single public package function from a failing pytest assertion."""

import ast
import re

from self_healing_agent.schemas.dto import source_path

from .log_sanitizer import clean
from .traceback_parser import FRAME, parse


def diagnose(log, root):
    text = clean(log)
    if FRAME.search(text):
        result = parse(log)
        result["location"] = "traceback"
        return result
    calls = re.findall(r"^>?\s*assert ([a-zA-Z]\w*)\.([a-zA-Z]\w*)\(", text, re.M)
    if (
        len(calls) != 1
        or len(re.findall(r"^E +(AssertionError: )?assert ", text, re.M)) != 1
    ):
        raise ValueError("ambiguous or missing assertion")
    package, name = calls[0]
    init = root / "src" / package / "__init__.py"
    if init.resolve() != init or not init.is_file():
        raise ValueError("unknown package")
    exports = []
    for item in ast.parse(init.read_text()).body:
        if not isinstance(item, ast.ImportFrom):
            continue
        for alias in item.names:
            if (alias.asname or alias.name) != name:
                continue
            if item.level > 1 or not item.module:
                raise ValueError("unsafe export")
            module = f"{package}.{item.module}" if item.level else item.module
            if not module.startswith(package + "."):
                raise ValueError("external export")
            exports.append((module, alias.name))
    if len(exports) != 1:
        raise ValueError("ambiguous export")
    module, name = exports[0]
    path = source_path("src/" + module.replace(".", "/") + ".py")
    file = root / path
    if file.resolve() != file or not file.is_file():
        raise ValueError("unsafe export")
    functions = [
        n
        for n in ast.parse(file.read_text()).body
        if isinstance(n, ast.FunctionDef) and n.name == name
    ]
    if len(functions) != 1:
        raise ValueError("ambiguous target")
    return dict(
        path=path,
        line=functions[0].lineno,
        function=name,
        exception="AssertionError",
        message=text[-900:],
        assertion=next(x for x in text.splitlines() if "assert " in x),
        location="inferred export",
    )
