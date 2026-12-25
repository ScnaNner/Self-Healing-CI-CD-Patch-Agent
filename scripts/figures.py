import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

out = Path("docs/final_report_ieee_trans_2022/figures")
rows = json.loads(
    Path("benchmarks/results/colab/1797794049669525000/cases.json").read_text()
)
assert len(rows) == 50
font = Path("/System/Library/Fonts/Supplemental/Arial.ttf")
if font.exists():
    font_manager.fontManager.addfont(font)
plt.rcParams.update(
    {
        "font.family": "Arial" if font.exists() else "DejaVu Sans",
        "font.size": 8.5,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)
navy = "#17324a"
teal = "#067c76"


def save(fig, name):
    for ext in ("png", "svg"):
        fig.savefig(out / (name + "." + ext), dpi=600)


fig, ax = plt.subplots(figsize=(3.5, 1.97))
fig.subplots_adjust(left=0.15, right=0.975, bottom=0.23, top=0.83)
for group, marker, color in [(0, "o", navy), (1, "^", teal), (2, "x", "#ab501a")]:
    series = [
        r for r in rows if (2 if r["state"] != "REPORTED" else int(r["k"] > 1)) == group
    ]
    ax.scatter(
        [r["case"] for r in series],
        [r["seconds"] for r in series],
        s=16,
        marker=marker,
        c=color,
        label=["First pass", "Retry passed", "Escalated"][group],
    )
ax.set(ylim=(0, 47), xlim=(0, 51), xlabel="Fixture number", ylabel="Elapsed time (s)")
ax.axhline(44, color="#7b8186", ls="--", lw=0.65)
ax.set_xticks([1, 10, 20, 30, 40, 50])
ax.set_yticks([0, 10, 20, 30, 40])
ax.yaxis.grid(color="#d0d8df", linewidth=0.5)
ax.set_axisbelow(True)
ax.legend(
    ncol=3,
    loc="lower center",
    bbox_to_anchor=(0.46, 1.01),
    columnspacing=0.6,
    handletextpad=0.15,
    handlelength=1,
    frameon=False,
    fontsize=8,
)
save(fig, "timing_l4")
fig, ax = plt.subplots(figsize=(3.5, 1.8))
ax.set_position([0, 0, 1, 1])
ax.set(xlim=(0, 1), ylim=(0, 1))
ax.axis("off")
for i, (title, detail) in enumerate(
    [
        ("Failure", "Verify signature and parse traceback"),
        ("Context", "Select source scope and assertion"),
        ("Proposal", "Decode a typed replacement"),
        ("Decision", "Check syntax, imports and policy"),
        ("Verification", "Run isolated pytest and read XML"),
        ("Review", "Write incident report and diff hash"),
    ]
):
    y = 0.92 - 0.164 * i
    ax.text(0.062, y, title, weight="bold", color=navy, va="center")
    ax.text(0.34, y, detail, va="center", fontsize=8)
    ax.scatter([0.025], [y], s=16, color=teal)
    if i < 5:
        ax.plot([0.025, 0.025], [y - 0.026, y - 0.14], lw=1, color=teal)
save(fig, "pipeline")
