#!/usr/bin/env python3
"""Turn ppa/results/ppa_*.csv into the README PPA table and docs/img/ppa.png.

    python scripts/ppa_report.py            # update README.md and the plots
    python scripts/ppa_report.py --check    # exit 1 if README.md is out of date

The table goes between the markers <!-- PPA-TABLE:BEGIN --> and
<!-- PPA-TABLE:END --> in README.md. The vendor CSV files (ppa_vivado.csv,
ppa_quartus.csv) come from ppa/vcad/parse_reports.py, run where the FPGA tools
are installed (see ppa/README.md).

If ppa/results/ppa_yosys.csv exists (ppa/yosys/run_yosys.py), a second block,
"Yosys estimate", lists the configurations that have no vendor result yet. It
is labelled as a pre-route estimate and disappears row by row as vendor
results arrive. The same CSV is drawn to docs/img/ppa_yosys.png.
"""
import argparse
import csv
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
RES = ROOT / "ppa" / "results"
BEGIN, END = "<!-- PPA-TABLE:BEGIN -->", "<!-- PPA-TABLE:END -->"
COLORS = {"vivado": "#257de0", "quartus": "#f47230"}
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"


def set_root(root):
    """Point the script at another repository (used by --root and the tests)."""
    global ROOT, RES
    ROOT = pathlib.Path(root).resolve()
    RES = ROOT / "ppa" / "results"


def load(tool):
    p = RES / f"ppa_{tool}.csv"
    if not p.exists():
        return {}
    with open(p, newline="") as f:
        return {r["config"]: r for r in csv.DictReader(f)}


def configs():
    """(name, top, clock_ns, params) in the order of ppa/configs.txt."""
    out = []
    for line in (ROOT / "ppa" / "configs.txt").read_text().splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        params = parts[3] if len(parts) > 3 and parts[3] != "-" else ""
        out.append((parts[0], parts[1], float(parts[2]), params))
    return out


def f(x, nd=0):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "n/a"
    return f"{v:,.{nd}f}"


def lut_cell(row):
    """LUT count, with the LUTs used as memory in brackets."""
    lut = f(row.get("lut"))
    try:
        ram = int(float(row.get("lutram") or 0))
    except ValueError:
        ram = 0
    return lut + (f" ({f(ram)} as RAM)" if ram else "")


def table():
    viv, qua = load("vivado"), load("quartus")
    head = "| Config | Parameters | LUT | FF | BRAM | DSP | Fmax (MHz) | Dynamic power (mW) |"
    sep = "|---|---|--:|--:|--:|--:|--:|--:|"
    if qua:
        head += " Agilex 3 ALM | Agilex 3 FF | M20K | Agilex 3 DSP | Agilex 3 Fmax (MHz) |"
        sep += "--:|--:|--:|--:|--:|"
    rows = [head, sep]
    for name, _top, _clk, params in configs():
        v, q = viv.get(name, {}), qua.get(name, {})
        lut = lut_cell(v) if v else "n/a"
        try:
            pw = f(float(v["dyn_power_w"]) * 1000, 0)
        except (KeyError, TypeError, ValueError):
            pw = "n/a"
        row = (f"| `{name}` | {params.replace(',', ', ') or '(defaults)'} | {lut} "
               f"| {f(v.get('ff')) if v else 'n/a'} | {f(v.get('bram'), 1) if v else 'n/a'} "
               f"| {f(v.get('dsp')) if v else 'n/a'} | {f(v.get('fmax_mhz')) if v else 'n/a'} | {pw} |")
        if qua:
            row += (f" {f(q.get('alm')) if q else 'n/a'} | {f(q.get('ff')) if q else 'n/a'} "
                    f"| {f(q.get('ram_blocks')) if q else 'n/a'} | {f(q.get('dsp')) if q else 'n/a'} "
                    f"| {f(q.get('restricted_fmax_mhz') or q.get('fmax_mhz')) if q else 'n/a'} |")
        rows.append(row)
    any_v = next(iter(viv.values()), {})
    notes = [
        "",
        f"- **Vivado**: {any_v.get('tool', 'Vivado')}, part `{any_v.get('part', 'xczu7ev-ffvc1156-2-e')}` "
        "(ZCU104), out-of-context, placed and routed. Fmax = 1 / (clock period − WNS), capped by the "
        "clock pulse-width limit. BRAM counts RAMB36 tiles (a RAMB18 is 0.5).",
        "- **Dynamic power** is Vivado's vectorless estimate at the constrained clock, so compare it "
        "between configurations, not against measurements.",
    ]
    if qua:
        any_q = next(iter(qua.values()), {})
        notes.append(
            f"- **Agilex 3**: {any_q.get('tool', 'Quartus Prime Pro')}, part `{any_q.get('part', 'Agilex 3')}`, "
            "all ports except the clock as virtual pins, restricted Fmax from the timing analyzer.")
    notes.append("- n/a means the run is missing or failed. Raw tool reports are not committed; the "
                 "parsed CSV files are in [`ppa/results/`](ppa/results/).")
    return "\n".join(rows + notes + yosys_block(viv, qua))


def yosys_block(viv, qua):
    """Lines of the "Yosys estimate" block: one row per configuration that has
    a Yosys result and no vendor result. Empty when there is nothing to show."""
    yos = load("yosys")
    todo = [c for c in configs() if c[0] in yos and c[0] not in viv and c[0] not in qua]
    if not todo:
        return []
    any_y = yos[todo[0][0]]
    lines = [
        "",
        "**Yosys estimate (pre-route).** No vendor result exists yet for the configurations "
        "below. These are synthesis-only cell counts, with no placement, routing, timing or "
        "power, so they are estimates and not final PPA.",
        "",
        "| Config | Parameters | LUT (est.) | LUT1 / 2 / 3 / 4 / 5 / 6 | FF (est.) | Carry (est.) "
        "| BRAM (est.) | DSP (est.) |",
        "|---|---|--:|--:|--:|--:|--:|--:|",
    ]
    for name, _top, _clk, params in todo:
        y = yos[name]
        sizes = " / ".join(f(y.get(f"lut{k}")) for k in range(1, 7))
        lines.append(
            f"| `{name}` | {params.replace(',', ', ') or '(defaults)'} | {lut_cell(y)} | {sizes} "
            f"| {f(y.get('ff'))} | {f(y.get('carry'))} | {f(y.get('bram'), 1)} | {f(y.get('dsp'))} |")
    lines += [
        "",
        f"- **Yosys**: {any_y.get('tool', 'Yosys')}, `synth_xilinx -family {any_y.get('family', 'xcup')}`, "
        "flattened, no I/O buffers. Carry is in CARRY8 units (Yosys maps CARRY4 cells; two make one "
        "unit). BRAM counts RAMB36 tiles (a RAMB18 is 0.5).",
        "- Expect differences from the vendor numbers: Vivado packs two small LUTs into one LUT6, "
        "and absorbs pipeline registers into DSP and block RAM primitives, which Yosys does not do "
        "for this family.",
    ]
    return lines


def style_axis(ax, title):
    ax.set_title(title, loc="left", fontsize=11, color=INK)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=INK2, labelsize=9, length=0)


def plot(path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    viv, qua = load("vivado"), load("quartus")
    names = [c[0] for c in configs() if c[0] in viv or c[0] in qua]
    if not names:
        return False
    y = list(range(len(names)))[::-1]
    panels = [("Logic (LUTs)", [("vivado", "lut")], None),
              ("Flip-flops", [("vivado", "ff")], None),
              ("Fmax (MHz)", [("vivado", "fmax_mhz")] + ([("quartus", "restricted_fmax_mhz")] if qua else []),
               ["Vivado (UltraScale+)", "Quartus (Agilex 3)"] if qua else None)]
    fig, axes = plt.subplots(1, 3, figsize=(12, 0.45 * len(names) + 1.6), sharey=True)
    src = {"vivado": viv, "quartus": qua}
    for ax, (title, series, labels) in zip(axes, panels):
        h = 0.7 / len(series)
        for i, (tool, col) in enumerate(series):
            vals = []
            for n in names:
                try:
                    vals.append(float(src[tool].get(n, {}).get(col) or "nan"))
                except ValueError:
                    vals.append(float("nan"))
            off = (len(series) - 1) / 2 - i
            ax.barh([yy + off * h for yy in y], vals, height=h * 0.85, color=COLORS[tool],
                    label=labels[i] if labels else None)
        style_axis(ax, title)
        if labels:
            ax.legend(frameon=False, fontsize=8, loc="lower right", labelcolor=INK2)
    axes[0].set_yticks(y)
    axes[0].set_yticklabels(names, fontsize=9, color=INK)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


def plot_yosys(path):
    """Bar chart of the Yosys estimates for every configuration in ppa_yosys.csv."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    yos = load("yosys")
    names = [c[0] for c in configs() if c[0] in yos]
    if not names:
        return False

    def col(key):
        out = []
        for n in names:
            try:
                out.append(float(yos[n].get(key) or 0))
            except ValueError:
                out.append(0.0)
        return out

    def labels(ax, ypos, vals, nd=0):
        """Write each non-zero value at the end of its bar."""
        top = max(vals) if vals and max(vals) > 0 else 1.0
        for yy, v in zip(ypos, vals):
            if v:
                ax.text(v + 0.015 * top, yy, f"{v:,.{nd}f}".rstrip("0").rstrip(".") if nd else f"{v:,.0f}",
                        va="center", ha="left", fontsize=8, color=INK2)
        ax.set_xlim(0, top * 1.16)

    def legend_below(ax):
        ax.legend(frameon=False, fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.09),
                  ncol=2, labelcolor=INK2, handlelength=1.2, columnspacing=1.2)

    y = list(range(len(names)))[::-1]
    fig, axes = plt.subplots(1, 4, figsize=(13, 0.42 * len(names) + 2.3), sharey=True)
    lut, lutram = col("lut"), col("lutram")
    logic = [a - b for a, b in zip(lut, lutram)]
    axes[0].barh(y, logic, height=0.6, color="#257de0", label="logic")
    axes[0].barh(y, lutram, left=logic, height=0.6, color="#8e5cd9", label="used as memory")
    labels(axes[0], y, lut)
    legend_below(axes[0])
    axes[1].barh(y, col("ff"), height=0.6, color="#f47230")
    labels(axes[1], y, col("ff"))
    axes[2].barh(y, col("carry"), height=0.6, color="#00b894")
    labels(axes[2], y, col("carry"))
    h = 0.3
    dsp, bram = col("dsp"), col("bram")
    axes[3].barh([v + h / 2 for v in y], dsp, height=h * 0.9, color="#f2a600", label="DSP blocks")
    axes[3].barh([v - h / 2 for v in y], bram, height=h * 0.9, color="#8e5cd9",
                 label="block RAM (RAMB36 tiles)")
    labels(axes[3], [v + h / 2 for v in y], dsp)
    labels(axes[3], [v - h / 2 for v in y], bram, nd=1)
    axes[3].set_xlim(0, max(dsp + bram + [1.0]) * 1.16)
    legend_below(axes[3])
    for ax, title in zip(axes, ("LUTs", "Flip-flops", "Carry (CARRY8 units)", "Hard blocks")):
        style_axis(ax, title)
    axes[0].set_yticks(y)
    axes[0].set_yticklabels(names, fontsize=9, color=INK)
    tool = yos[names[0]].get("tool", "Yosys")
    fam = yos[names[0]].get("family", "xcup")
    fig.suptitle(f"Yosys estimate, pre-route ({tool}, synth_xilinx -family {fam})",
                 x=0.01, ha="left", fontsize=11, color=INK2)
    fig.tight_layout(rect=(0, 0.04, 1, 0.95))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description="README PPA table and plots from ppa/results/*.csv.")
    ap.add_argument("--check", action="store_true", help="only check that README.md is up to date")
    ap.add_argument("--root", help="repository root (default: the folder above this script)")
    a = ap.parse_args(argv)
    if a.root:
        set_root(a.root)
    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    if BEGIN not in text or END not in text:
        sys.exit("README.md has no PPA-TABLE markers")
    head, rest = text.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    new = f"{head}{BEGIN}\n{table()}\n{END}{tail}"
    if a.check:
        if new != text:
            sys.exit("README.md PPA table is out of date: run python scripts/ppa_report.py")
        return
    readme.write_text(new, encoding="utf-8", newline="\n")
    drew = plot(ROOT / "docs" / "img" / "ppa.png")
    drew_y = plot_yosys(ROOT / "docs" / "img" / "ppa_yosys.png")
    print("README.md table updated"
          + (", docs/img/ppa.png written" if drew else ", no vendor results to plot")
          + (", docs/img/ppa_yosys.png written" if drew_y else ""))


if __name__ == "__main__":
    main()
