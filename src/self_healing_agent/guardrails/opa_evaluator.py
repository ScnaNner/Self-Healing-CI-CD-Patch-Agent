import ast
import difflib
from collections import Counter

import httpx


def assertions(code):
    return Counter(
        ast.dump(n) for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Assert)
    )


def changes(path, before, after, confidence):
    diff = list(
        difflib.unified_diff(
            before.splitlines(True), after.splitlines(True), "a/" + path, "b/" + path
        )
    )
    lines = sum(row.startswith(("+", "-")) for row in diff[2:])
    facts = dict(
        path=path,
        lines=lines,
        confidence=confidence,
        removed=bool(assertions(before) - assertions(after)),
        skip="pytest.mark.skip" in after,
    )
    return "".join(diff), facts


class OPA:
    def __init__(self, url):
        self.url = url + "/v1/data/healing/allow"

    async def allow(self, facts):
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            r = await client.post(self.url, json={"input": facts})
            r.raise_for_status()
            return r.json().get("result") is True
