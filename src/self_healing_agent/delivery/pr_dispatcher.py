import base64
import re

import httpx


async def dispatch(c, run, revision, path, old, new, body):
    token = c.github_token.get_secret_value()
    if (
        not c.publish
        or not token
        or not re.fullmatch(r"[\w.-]+/[\w.-]+", c.github_repo)
    ):
        raise ValueError("publication disabled")
    branch = "fix/self-heal-" + run
    async with httpx.AsyncClient(
        base_url="https://api.github.com/repos/" + c.github_repo + "/",
        headers={"Authorization": "Bearer " + token},
        trust_env=False,
    ) as client:

        async def call(method, url, **kw):
            response = await client.request(method, url, **kw)
            response.raise_for_status()
            return response.json()

        base = await call("GET", "commits/" + c.base_branch)
        file = await call("GET", "contents/" + path, params={"ref": revision})
        if base["sha"] != revision or base64.b64decode(file["content"]) != old.encode():
            raise ValueError("stale checkout")
        await call(
            "POST", "git/refs", json=dict(ref="refs/heads/" + branch, sha=revision)
        )
        await call(
            "PUT",
            "contents/" + path,
            json=dict(
                branch=branch,
                sha=file["sha"],
                message="Propose tested repair",
                content=base64.b64encode(new.encode()).decode(),
            ),
        )
        pr = await call(
            "POST",
            "pulls",
            json=dict(
                title="Review CI repair " + run,
                body=body,
                head=branch,
                base=c.base_branch,
                draft=True,
            ),
        )
        return pr["html_url"]
