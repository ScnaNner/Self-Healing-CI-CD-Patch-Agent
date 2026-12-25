import ast
import re

from .log_sanitizer import clean


def slice_context(code, line, dependency_diff):
    tree = ast.parse(code)
    nodes = [
        n
        for n in ast.walk(tree)
        if isinstance(
            n,
            (
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.ClassDef,
                ast.Import,
                ast.ImportFrom,
            ),
        )
        and n.lineno <= line <= n.end_lineno
    ]
    if not nodes:
        raise ValueError("no enclosing scope")
    node = min(nodes, key=lambda n: n.end_lineno - n.lineno)
    start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
    scope = "".join(code.splitlines(True)[start - 1 : node.end_lineno])
    if len(scope) > 12000:
        raise ValueError("scope too large")
    deps = re.findall(
        r"""^[+-]\s*["']?[\w.-]+\s*(?:[=~<>!^]+)\s*["']?[\d.]+""",
        clean(dependency_diff),
        re.M,
    )
    extra = {}
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        parents = [
            n for n in nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        if parents:
            fn = min(parents, key=lambda n: n.end_lineno - n.lineno)
            extra["enclosing_signature"] = f"{fn.name}({ast.unparse(fn.args)})"[:512]
            extra["read_only_context"] = ast.get_source_segment(code, fn)[:1800]
    return dict(
        **extra,
        scope=scope,
        imports=[
            ast.unparse(n)
            for n in tree.body
            if isinstance(n, (ast.Import, ast.ImportFrom))
        ][:30],
        dependencies=deps[:12],
    )
