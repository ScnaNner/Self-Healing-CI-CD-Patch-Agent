import asyncio
import json
import os
import threading
from datetime import datetime, timezone

_lock = threading.Lock()


class PromptAuditLogger:
    def __init__(self, path, model=None):
        self.model = model
        self.path = path

    def _append(self, row):
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "a", encoding="utf8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    async def record(self, run_id, iteration_k, event, **data):
        await asyncio.to_thread(
            self._append,
            dict(
                timestamp=datetime.now(timezone.utc).isoformat(),
                model=self.model,
                run_id=run_id,
                iteration_k=iteration_k,
                event=event,
                **data,
            ),
        )
