import ast
import copy
from collections import Counter

BLOCKED = frozenset(
    "os sys subprocess socket pty ctypes pickle marshal webbrowser telnetlib ftplib pytest builtins pathlib shutil importlib requests urllib http multiprocessing".split()
)
FORBIDDEN = frozenset(
    "eval exec compile breakpoint open globals locals getattr setattr delattr vars input system popen fork".split()
)


class PatchASTSecurityVisitor(ast.NodeVisitor):
    def __init__(self):
        self.errors = set()

    def check(self, name):
        if name in FORBIDDEN or name.startswith(("__", "exec")):
            self.errors.add(name)

    def visit_Name(self, node):
        self.check(node.id)

    def visit_Attribute(self, node):
        self.check(node.attr)
        self.generic_visit(node)

    def visit_Import(self, node):
        for alias in node.names:
            if alias.name.split(".")[0] in BLOCKED:
                self.errors.add(alias.name)

    def visit_ImportFrom(self, node):
        if node.module and node.module.split(".")[0] in BLOCKED:
            self.errors.add(node.module)
        for alias in node.names:
            self.check(alias.name)


def _bindings(tree):
    """Track restricted module bindings, including simple assignment aliases."""
    aliases = set()
    assignments = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for item in node.names:
                root = (
                    (node.module or "")
                    if isinstance(node, ast.ImportFrom)
                    else item.name
                )
                if root.split(".")[0] in BLOCKED or item.name in FORBIDDEN:
                    aliases.add(item.asname or item.name.split(".")[0])
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            while isinstance(value, ast.Attribute):
                value = value.value
            if isinstance(value, ast.Name):
                assignments.extend(
                    (value.id, t.id) for t in targets if isinstance(t, ast.Name)
                )
    while True:
        new = {
            target
            for source, target in assignments
            if source in aliases or source in FORBIDDEN
        }
        if new <= aliases:
            return aliases
        aliases.update(new)


def _findings(tree):
    """Count restricted statements by lexical scope, control path and full AST."""
    result = Counter()
    aliases = _bindings(tree)

    def visit(node, context):
        # Compare the header separately so a harmless edit in a branch does not
        # make every existing sensitive operation in the same function new.
        header = copy.copy(node)
        blocks = []
        for field, value in ast.iter_fields(node):
            if (
                isinstance(value, list)
                and value
                and isinstance(value[0], (ast.stmt, ast.excepthandler, ast.match_case))
            ):
                blocks.append((field, value))
                setattr(header, field, [])
        signature = ast.dump(header)
        visitor = PatchASTSecurityVisitor()
        visitor.visit(header)
        for n in ast.walk(header):
            if (
                isinstance(n, ast.Name)
                and isinstance(n.ctx, ast.Load)
                and n.id in aliases
            ):
                visitor.errors.add(n.id)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            visitor.errors.add("new import")
        for error in visitor.errors:
            result[(context, signature, error)] += 1
        for field, children in blocks:
            path = (*context, (signature, field))
            for child in children:
                visit(child, path)

    visit(tree, ())
    return result


def inspect_source(code, original):
    try:
        tree = ast.parse(code)
        compile(tree, "candidate", "exec")
        baseline = ast.parse(original)
        compile(baseline, "original", "exec")
        delta = _findings(tree) - _findings(baseline)
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return ["syntax"]
    return sorted({error for _, _, error in delta})


def imports(tree):
    return {
        ast.dump(n)
        for n in ast.walk(tree)
        if isinstance(n, (ast.Import, ast.ImportFrom))
    }
