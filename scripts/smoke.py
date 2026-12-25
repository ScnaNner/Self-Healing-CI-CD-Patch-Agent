"""Signed in-process webhook with real OPA service and Docker. No live model or remote writes."""

import hmac
import json
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from benchmarks.cases.build import generate
from self_healing_agent.config import Settings
from self_healing_agent.ingestion.webhook_router import create_app

case = generate()[0]


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        for path, key in [
            ("src/task.py", "source"),
            ("tests/test_example.py", "tests"),
        ]:
            (root / path).parent.mkdir()
            (root / path).write_text(case[key])
        c = Settings(
            _env_file=None,
            webhook_secret="local-demo",
            target_root=root,
            publish=False,
            llm_provider="replay",
        )
        raw = json.dumps(
            dict(
                conclusion="failure",
                log="src/task.py:5: in repair\nAttributeError: field lacks type_",
                revision="0" * 40,
            )
        ).encode()
        signature = hmac.digest(b"local-demo", raw, "sha256").hex()
        with TestClient(create_app(c)) as client:
            res = client.post(
                "/webhook/github",
                content=raw,
                headers={"x-hub-signature-256": "sha256=" + signature},
            )
            res.raise_for_status()
            events = client.get("/events/" + res.json()["run_id"]).text
            print(events)
            assert "SANDBOX_VERIFIED" in events and "REPORTED" in events


if __name__ == "__main__":
    main()
