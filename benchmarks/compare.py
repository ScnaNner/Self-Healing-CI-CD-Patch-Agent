"""Summarize complete paired runs, keeping judge coverage separate."""

import argparse
import json
from pathlib import Path

from scripts.live_evidence import analyze, load


def paired(a, b):
    expected = list(range(1, 51))
    for group in (a, b):
        if [r["case"] for r in group] != expected or not all(
            isinstance(r["passed"], bool) for r in group
        ):
            raise ValueError("Expected two complete, ordered groups of 50")
    categories = {"gain": [], "loss": [], "both": [], "neither": []}
    for x, y in zip(a, b):
        group = (
            ("both" if x["passed"] else "gain")
            if y["passed"]
            else ("loss" if x["passed"] else "neither")
        )
        categories[group].append(x["case"])
    return dict(
        v1=sum(r["passed"] for r in a), v2=sum(r["passed"] for r in b), **categories
    )


def summarize(local=False):
    dest = Path("benchmarks/results") / ("local_pair" if local else "matched")
    model = "qwen3.5:9b-mlx" if local else "qwen4-35b-a3b"
    original, independent = [], []
    for name in ("v1", "v2"):
        folder = dest / name
        _, data = analyze(root=folder, generator=model)
        hidden = load(folder / "independent.json")
        for row, check in zip(data, hidden):
            if row["run_id"] != check["run_id"] or (
                check["passed"] and not row["passed"]
            ):
                raise ValueError("Mismatch in independent check")
        original.append(data)
        independent.append(hidden)
    results = dict(visible=paired(*original), independent=paired(*independent))
    (dest / "comparison.json").write_text(json.dumps(results, indent=2))
    print(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true")
    summarize(parser.parse_args().local)
