"""Give Gemini a separate checkpoint so judging can overlap the running local batch."""

import asyncio
import json

from .hybrid import JUDGE, ROOT, SUITE, read_key, save, score


async def watch():
    root = ROOT / "n50"
    index = root / "cases.json"
    checkpoint = root / "judgments.json"
    cases = json.loads(SUITE.read_text())
    verdicts = json.loads(checkpoint.read_text()) if checkpoint.exists() else {}
    key = read_key()
    while True:
        rows = json.loads(index.read_text()) if index.exists() else []
        for row in rows:
            run = row["run_id"]
            if run in verdicts:
                row.update(verdicts[run])
            if row["state"] != "REPORTED" or row["equivalent"] is not None:
                continue
            await score(root, cases, [row], 15, JUDGE, key=key, checkpoint=False)
            verdicts[run] = dict(equivalent=row["equivalent"], judge_model=JUDGE)
            tmp = checkpoint.with_suffix(".tmp")
            tmp.write_text(json.dumps(verdicts, indent=2))
            tmp.replace(checkpoint)
            await asyncio.sleep(15)
            break
        else:
            if len(rows) == 50:
                await asyncio.sleep(2)
                save(root, rows)
                print("All verified reports judged.")
                return
            await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(watch())
