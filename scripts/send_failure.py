"""CI step for GitHub Actions or Jenkins. Never send an unsigned payload."""

import hmac
import json
import os
import sys
import urllib.request
from pathlib import Path

raw = json.dumps(
    dict(
        conclusion="failure",
        revision=os.environ["REVISION"],
        log=Path(sys.argv[1]).read_text()[-90000:],
        dependency_diff=os.getenv("DEPENDENCY_DIFF", ""),
    )
).encode()
signature = hmac.digest(os.environ["WEBHOOK_SECRET"].encode(), raw, "sha256").hex()
req = urllib.request.Request(
    os.environ["WEBHOOK_URL"],
    raw,
    {"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + signature},
)
with urllib.request.urlopen(req, timeout=10) as response:
    print(response.read().decode())
