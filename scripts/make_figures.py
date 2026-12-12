#!/usr/bin/env python3
"""Render the encoder architecture and standard code-length examples."""

from collections import Counter
from math import log2
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams["svg.hashsalt"] = "canonical-huffman-fpga"
from matplotlib import pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from huffman import code_lengths  # noqa: E402

OUT = ROOT / "docs" / "img"
INK = "#191919"
BLUE = "#257de0"
GREEN = "#00b894"


def architecture():
    fig, ax = plt.subplots(figsize=(10.4, 2.8))
    ax.set(xlim=(0, 11.2), ylim=(0, 3.7))
    ax.axis("off")

    def box(x, y, width, text, color=BLUE):
        patch = FancyBboxPatch((x, y), width, 0.78, boxstyle="round,pad=.08",
                               facecolor="white", edgecolor=color, linewidth=1.7)
        ax.add_patch(patch)
        ax.text(x + width / 2, y + 0.39, text, ha="center", va="center", color=INK, fontsize=10)

    def arrow(start, end, color=BLUE):
        ax.annotate("", xy=end, xytext=start,
                    arrowprops={"arrowstyle": "->", "lw": 1.65, "color": color})

    box(0.2, 0.7, 1.6, "N input\nsymbols")
    box(2.4, 0.7, 2.2, "N parallel\ncode lookups")
    box(5.2, 0.7, 2.3, "Variable-width\nbit packer")
    box(8.1, 0.7, 2.6, "FIFO and serializer\nW bits per word")
    box(2.4, 2.24, 2.2, "Code-table load\nbetween packets", GREEN)
    for x, target in [(1.84, 2.3), (4.67, 5.11), (7.56, 8.0)]:
        arrow((x, 1.09), (target, 1.09))
    arrow((3.5, 2.15), (3.5, 1.57), GREEN)
    ax.text(0.2, 0.22, "Payload bits leave in codeword order, most significant bit first.",
            fontsize=9, color="#555555")
    fig.savefig(OUT / "encoder.png", dpi=150, bbox_inches="tight", pad_inches=0.10)
    diagram = OUT / "encoder.svg"
    fig.savefig(diagram, bbox_inches="tight", pad_inches=0.10, metadata={"Date": None})
    diagram.write_text("\n".join(line.rstrip() for line in diagram.read_text(encoding="utf-8").splitlines())
                       + "\n", encoding="utf-8", newline="\n")
    plt.close(fig)


def code_lengths_plot():
    distributions = {
        "Uniform bytes": Counter({i: 1 for i in range(256)}),
        "Geometric weights": Counter({i: max(1, round(10_000 * 0.8**i)) for i in range(256)}),
        "One symbol at 99%": Counter({0: 25_245, **{i: 1 for i in range(1, 256)}}),
    }
    entropy, average = [], []
    for counts in distributions.values():
        total = sum(counts.values())
        probabilities = {symbol: weight / total for symbol, weight in counts.items()}
        lengths = code_lengths(counts, 12)
        entropy.append(-sum(p * log2(p) for p in probabilities.values()))
        average.append(sum(probabilities[symbol] * length for symbol, length in lengths.items()))

    fig, ax = plt.subplots(figsize=(7.4, 3.5), layout="constrained")
    rows = range(len(entropy))
    ax.barh([i - .18 for i in rows], average, .33, color=BLUE, label="Canonical code, cap 12")
    ax.barh([i + .18 for i in rows], entropy, .33, color=GREEN, label="Symbol entropy")
    ax.set_yticks(list(rows), list(distributions))
    ax.invert_yaxis()
    ax.set(xlabel="Bits per symbol", xlim=(0, 8.6))
    ax.grid(axis="x", color="#e6e6e6")
    ax.set_axisbelow(True)
    ax.legend(frameon=False, loc="lower right")
    for position in ("top", "right"):
        ax.spines[position].set_visible(False)
    fig.savefig(OUT / "code_lengths.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    architecture()
    code_lengths_plot()
