"""Generate presentation figures for Skill Forge into docs/figures/.

Reads the metrics straight from the benchmark reports so the charts can
never drift from the real numbers:
  - benchmarks/output/REPORT.md  (run `python -m benchmarks.eval_suite --mode dry-run` first)
  - docs/LIVE_RUN_REPORT.md      (saved report of the first live run)
  - docs/LIVE_RUN_2_REPORT.md    (saved report of the live run after the fixes)

Usage:
    python scripts/make_figures.py
"""

import re
import sys
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Patch

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "figures"

# Validated categorical palette (slots 1-3) + chart chrome, light mode.
BLUE = "#257de0"
ORANGE = "#f47230"
AQUA = "#00b894"
INK = "#191919"
INK_2 = "#666666"
GRID = "#e6e6e6"
SURFACE = "#ffffff"

RATE_METRICS = [
    "Zero-Shot Attempt-1 Pass Rate",
    "Final Self-Healed Pass Rate",
    "AST Adversarial Interception Rate",
    "Warm-Start Hit Rate",
]
RATE_LABELS = [
    "Passed on first try",
    "Passed after self-healing",
    "Attacks blocked by AST gate",
    "Warm-start reuse hits",
]

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 12,
    "text.color": INK,
    "axes.labelcolor": INK_2,
    "xtick.color": INK_2,
    "ytick.color": INK,
})


def parse_report(path: Path, mode: str) -> dict:
    """Read the metrics of a benchmark report; stop with a clear message if it does not fit."""
    how_to_fix = "Run the full benchmark first: python -m benchmarks.eval_suite --mode dry-run"
    if not path.exists():
        sys.exit(f"ERROR: {path} does not exist. {how_to_fix}")
    text = path.read_text(encoding="utf-8")
    if f"**Mode:** {mode}" not in text:
        sys.exit(f"ERROR: {path} is not a {mode} report. {how_to_fix}")

    def value(name: str, pattern: str) -> float:
        match = re.search(rf"\| {re.escape(name)} \| {pattern}", text)
        if match is None:
            sys.exit(f"ERROR: {path} has no value for '{name}'. {how_to_fix}")
        return float(match.group(1))

    metrics = {name: value(name, r"\d+/\d+ \(([\d.]+)%\)") for name in RATE_METRICS}
    for name in ("Avg Cold-Start Latency", "Avg Warm-Start Latency"):
        metrics[name] = value(name, r"([\d.]+) ms")
    return metrics


def run_date(path: Path) -> str:
    generated = re.search(r"\*\*Generated:\*\* (\S+)", path.read_text(encoding="utf-8")).group(1)
    return f"{datetime.fromisoformat(generated):%d %b %Y}".lstrip("0")


def results_chart(series: list[tuple[str, str, dict]]) -> None:
    """series: (label, colour, metrics) of each run, from top to bottom."""
    fig, ax = plt.subplots(figsize=(10, 6), facecolor=SURFACE)
    bar_h = 0.24
    gap = 0.03  # surface gap between neighbouring bars
    for i, metric in enumerate(RATE_METRICS):
        middle = len(RATE_METRICS) - 1 - i
        for j, (_, color, metrics) in enumerate(series):
            y = middle + ((len(series) - 1) / 2 - j) * (bar_h + gap)
            ax.barh(y, metrics[metric], height=bar_h, color=color)
            ax.text(metrics[metric] + 1.2, y, f"{metrics[metric]:.0f}%", va="center", fontsize=11, color=INK,
                    bbox=dict(facecolor=SURFACE, edgecolor="none", pad=1))  # hides the grid line behind

    ax.set_yticks(range(len(RATE_METRICS)))
    ax.set_yticklabels(list(reversed(RATE_LABELS)))
    ax.set_xlim(0, 112)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.set_xticklabels(["0%", "25%", "50%", "75%", "100%"])
    ax.xaxis.grid(True, color=GRID, linewidth=1)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(axis="y", length=0)

    fig.legend(
        handles=[Patch(color=color, label=label) for label, color, _ in series],
        loc="upper left", bbox_to_anchor=(0.01, 0.925), ncol=len(series), frameon=False,
        fontsize=10.5, labelcolor=INK_2, handlelength=1.2, columnspacing=1.6,
    )
    fig.suptitle("Skill Forge benchmark: 30 tasks", x=0.02, ha="left",
                 fontsize=15, fontweight="bold", y=0.97)
    fig.text(0.02, 0.02,
             "In the first live run, Google's bigger model ran out of free quota, so a failed first try had no "
             "model left to retry with.\nNow each model stands in for the other, and the fast one thinks "
             "before it writes.",
             fontsize=9.5, color=INK_2, linespacing=1.5)
    fig.tight_layout(rect=(0, 0.08, 1, 0.89))
    fig.savefig(OUT / "results_dry_vs_live.png", dpi=200)
    plt.close(fig)


def latency_figure(dry: dict) -> None:
    cold = dry["Avg Cold-Start Latency"] / 1000
    warm = dry["Avg Warm-Start Latency"]
    speedup = dry["Avg Cold-Start Latency"] / dry["Avg Warm-Start Latency"]

    fig = plt.figure(figsize=(10, 3.2), facecolor=SURFACE)
    fig.text(0.04, 0.80, "Reusing a remembered tool vs. building a new one",
             fontsize=15, fontweight="bold")
    fig.text(0.04, 0.38, f"{speedup:.0f}× faster", fontsize=48, fontweight="bold",
             color=INK)
    fig.text(0.54, 0.52, f"Build new tool (cold start):  {cold:.1f} s", fontsize=14,
             color=INK)
    fig.text(0.54, 0.36, f"Reuse from memory (warm start):  {warm:.0f} ms", fontsize=14,
             color=INK)
    fig.text(0.04, 0.10,
             "Dry-run averages, both measured through the pipeline. A warm start needs no LLM call "
             "(0 tokens) and no sandbox run.", fontsize=9.5, color=INK_2)
    fig.savefig(OUT / "warm_start_speedup.png", dpi=200)
    plt.close(fig)


def architecture_diagram() -> None:
    fig, ax = plt.subplots(figsize=(12, 9), facecolor=SURFACE)
    ax.set_xlim(0, 120)
    ax.set_ylim(0, 91)
    ax.axis("off")

    def box(x, y, w, h, title, subtitle, edge):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.4,rounding_size=1.6",
                                    linewidth=2, edgecolor=edge, facecolor=SURFACE))
        ax.text(x + w / 2, y + h * 0.63, title, ha="center", va="center",
                fontsize=12.5, fontweight="bold", color=INK)
        ax.text(x + w / 2, y + h * 0.28, subtitle, ha="center", va="center",
                fontsize=10, color=INK_2)

    def arrow(start, end, color=INK_2, dashed=False, rad=0.0, label=None, label_xy=None):
        ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=16,
                                     linewidth=1.6, color=color,
                                     linestyle=(0, (5, 4)) if dashed else "solid",
                                     connectionstyle=f"arc3,rad={rad}"))
        if label:
            ax.text(*label_xy, label, fontsize=10, color=color, ha="center", va="center",
                    bbox=dict(facecolor=SURFACE, edgecolor="none", pad=1.5))

    cx, w, h = 50, 36, 8.5
    left = cx - w / 2
    rows = {"task": 76, "lookup": 63, "arch": 50, "gate": 37, "sandbox": 24, "commit": 11}

    box(left, rows["task"], w, h, "New task request", "e.g. “parse an ISO-8601 duration”", INK_2)
    box(left, rows["lookup"], w, h, "1 · Semantic lookup", "fastembed + Qdrant memory", BLUE)
    box(left, rows["arch"], w, h, "2 · Tool Architect", "Gemini writes code + fuzz tests", BLUE)
    box(left, rows["gate"], w, h, "3 · AST security gate", "static check, no code runs", ORANGE)
    box(left, rows["sandbox"], w, h, "4 · Docker sandbox", "locked container runs the tests", ORANGE)
    box(left, rows["commit"], w, h, "5 · Register + hot-load", "saved to memory, live on MCP", BLUE)

    for a, b in (("task", "lookup"), ("lookup", "arch"), ("arch", "gate"),
                 ("gate", "sandbox"), ("sandbox", "commit")):
        arrow((cx, rows[a] - 0.4), (cx, rows[b] + h + 0.4))

    # Final destination
    box(84, rows["commit"], 32, h, "Tool ready to use", "every call in a new container", INK)
    arrow((left + w + 0.4, rows["commit"] + h / 2), (84 - 0.4, rows["commit"] + h / 2))

    # Warm-start shortcut
    arrow((left + w + 0.4, rows["lookup"] + h / 2), (100, rows["commit"] + h + 0.6),
          color=BLUE, dashed=True, rad=-0.25,
          label="match ≥ 0.85 and same job\n→ reuse instantly", label_xy=(94, 52))

    # Self-healing retry loop on the left
    for src in ("gate", "sandbox"):
        arrow((left - 0.4, rows[src] + h / 2), (left - 0.4, rows["arch"] + h / 2),
              color=ORANGE, dashed=True, rad=-0.45 if src == "gate" else -0.6)
    ax.text(9, 37.5, "fail → send exact\nerror back, at most\n3 attempts in total",
            fontsize=10, color=INK, ha="center", va="center")

    # Legend
    for i, (color, label) in enumerate(((BLUE, "automated step"), (ORANGE, "safety check"))):
        ax.add_patch(FancyBboxPatch((70 + i * 22, 1.2), 2.6, 2.6, boxstyle="round,pad=0.1",
                                    linewidth=2, edgecolor=color, facecolor=SURFACE))
        ax.text(74 + i * 22, 2.5, label, fontsize=10, color=INK_2, va="center")

    ax.text(1, 89.5, "Skill Forge: self-healing tool synthesis loop", fontsize=16,
            fontweight="bold", color=INK, va="center")
    fig.tight_layout()
    fig.savefig(OUT / "architecture.png", dpi=200)
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    dry = parse_report(ROOT / "benchmarks" / "output" / "REPORT.md", mode="dry-run")
    before, after = ROOT / "docs" / "LIVE_RUN_REPORT.md", ROOT / "docs" / "LIVE_RUN_2_REPORT.md"
    architecture_diagram()
    results_chart([
        ("Dry run (no LLM, reproducible)", BLUE, dry),
        (f"First live run with Gemini ({run_date(before)})", ORANGE, parse_report(before, mode="live")),
        (f"After the fixes ({run_date(after)})", AQUA, parse_report(after, mode="live")),
    ])
    latency_figure(dry)
    for path in sorted(OUT.glob("*.png")):
        print(path.relative_to(ROOT))


if __name__ == "__main__":
    main()
