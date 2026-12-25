import hashlib
import json
from html import escape
from pathlib import Path


def digest(diff):
    return hashlib.sha256(diff.encode()).hexdigest()


def report(directory, run, revision, dto, diff, result, k):
    folder = Path(directory) / run
    folder.mkdir(parents=True, exist_ok=True)
    incident = dict(
        **dto.ieee829_incident.model_dump(),
        summary=dto.diagnosis,
        revision=revision,
        expected="All pytest cases pass",
    )
    summary = dict(
        **result,
        iteration=k,
        patch_sha256=digest(diff),
        environment="healing-sandbox:local",
        review="Human approval required",
    )
    data = {"TIR": incident, "TSR": summary}
    body = "## IEEE 829 test evidence\n"
    for name, fields in data.items():
        body += f"\n### {name}\n"
        for key, value in fields.items():
            body += f"- {key.replace('_', ' ')} <code>{escape(str(value))}</code>\n"
    (folder / "report.json").write_text(json.dumps(data, indent=2))
    (folder / "report.md").write_text(body)
    (folder / "change.diff").write_text(diff)
    return body
