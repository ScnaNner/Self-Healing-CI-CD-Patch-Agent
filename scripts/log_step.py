"""Append a development action. Pass the full student turn via --prompt when applicable."""

import argparse
import json
from datetime import datetime, timezone

p = argparse.ArgumentParser()
p.add_argument("phase")
p.add_argument("step")
p.add_argument("artifacts", nargs="*")
p.add_argument("--prompt")
p.add_argument("--review", default="Awaiting student review.")
a = p.parse_args()
with open("docs/prompt_logs/development_prompt_log.jsonl", "a") as f:
    print(
        json.dumps(
            dict(
                timestamp=datetime.now(timezone.utc).isoformat(),
                development_phase=a.phase,
                user_prompt=a.prompt,
                step=a.step,
                model_used="Codex (development)",
                generated_artifacts=a.artifacts,
                human_verification_notes=a.review,
            ),
            ensure_ascii=False,
        ),
        file=f,
    )
