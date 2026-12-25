"""Download public source snapshots without executing the upstream code."""

import json
import subprocess
from pathlib import Path

dest = Path(".qa/real")
dest.mkdir(parents=True, exist_ok=True)
rows = json.loads(Path("benchmarks/real_cases/pool.json").read_text())
for repo, n, base, fix, path in rows[:3] + [
    [
        "python-humanize/humanize",
        250,
        "8059ebe1732c89177709476165f6e87cc76fe1b7",
        "2968d44280a68f775db73ddeb2f2fc6c05edac84",
        "",
    ]
]:
    for sha in [base, fix]:
        target = dest / f"{sha}.tar.gz"
        if not target.exists():
            temp = target.with_suffix(".part")
            subprocess.run(
                [
                    "curl",
                    "--retry",
                    "2",
                    "--max-time",
                    "45",
                    "-fsSL",
                    f"https://codeload.github.com/{repo}/tar.gz/{sha}",
                    "-o",
                    str(temp),
                ],
                check=True,
            )
            temp.replace(target)
