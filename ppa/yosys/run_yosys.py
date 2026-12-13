#!/usr/bin/env python3
"""Open-source PPA estimate: synthesize every configuration with Yosys and
count the FPGA primitives.

    python ppa/yosys/run_yosys.py                 # ppa/files.txt + ppa/configs.txt
    python ppa/yosys/run_yosys.py --alm           # also the Intel ALM flow
    python ppa/yosys/run_yosys.py --files examples/sync_fifo/files.txt \\
        --configs examples/sync_fifo/configs.txt --out build/fifo.csv

For each line of the config list (NAME TOP CLK_NS PARAMS) the script runs

    read_verilog <files>; chparam -set <PARAMS> <TOP>
    synth_xilinx -family xcup -top <TOP> -flatten -noiopad -noclkbuf
    stat

and turns the cell counts printed by `stat` into one CSV row:

    ppa/results/ppa_yosys.csv
        config, tool, family, lut, lutram, ff, carry, bram, dsp,
        lut1..lut6, muxf, srl, carry4, carry8, ramb18, ramb36, uram

    lut     all LUTs: logic (lut1..lut6) plus LUTs used as memory
    lutram  LUTs used as distributed RAM or shift register (srl)
    carry   carry chain blocks in CARRY8 units (two CARRY4 make one)
    bram    block RAM in RAMB36 tiles (a RAMB18 is 0.5)
    dsp     DSP48 blocks

With --alm it also runs `synth_intel_alm -family cyclonev` and writes
ppa_yosys_alm.csv (config, tool, family, alut, alut_arith, ff, m10k, mlab,
dsp, alut2..alut6, alut_not).

These are synthesis-only estimates: no placement, no routing, no timing and
no power. CLK_NS is not used. The numbers differ from vendor results (LUT
packing, register absorption into DSP and RAM blocks, carry mapping), so use
them to compare configurations and to catch regressions, not as final PPA.

Works with Yosys 0.33 (Ubuntu 24.04) and later: both `stat` text layouts are
parsed. Run folders go to ppa/runs/<NAME>/yosys/ (script, log, stat output).
Only the standard library is used. Exits non-zero if any configuration fails.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import os
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]

XILINX_COLUMNS = ["config", "tool", "family", "lut", "lutram", "ff", "carry", "bram", "dsp",
                  "lut1", "lut2", "lut3", "lut4", "lut5", "lut6", "muxf", "srl",
                  "carry4", "carry8", "ramb18", "ramb36", "uram"]
ALM_COLUMNS = ["config", "tool", "family", "alut", "alut_arith", "ff", "m10k", "mlab", "dsp",
               "alut2", "alut3", "alut4", "alut5", "alut6", "alut_not"]

# LUT sites taken by each distributed-RAM primitive (what Vivado reports as
# "LUT as Memory"). Shift registers (SRL16E, SRLC32E) take one LUT each.
LUTRAM_LUTS = {
    "RAM16X1S": 1, "RAM32X1S": 1, "RAM64X1S": 1, "RAM128X1S": 2, "RAM256X1S": 4, "RAM512X1S": 8,
    "RAM16X1D": 2, "RAM32X1D": 2, "RAM64X1D": 2, "RAM128X1D": 4, "RAM256X1D": 8,
    "RAM32M": 4, "RAM64M": 4, "RAM32M16": 8, "RAM64M8": 8, "RAM64X8SW": 8, "RAM32X16DR8": 8,
}
SRL_CELLS = ("SRL16", "SRL16E", "SRLC16", "SRLC16E", "SRLC32E")
FF_RE = re.compile(r"^(FD[CPRS]E?(_1)?|FDRSE|LD[CP]E?)$")


# ----------------------------------------------------------------------------
# Input lists
# ----------------------------------------------------------------------------
def read_list(path):
    """Non-empty, non-comment lines of a list file."""
    lines = []
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


def read_configs(path):
    """[(name, top, clk_ns, [(param, value), ...]), ...] from a config list.

    Every line needs exactly four fields: NAME TOP CLK_NS PARAMS, where PARAMS
    is '-' or NAME=VALUE pairs joined by commas."""
    out = []
    for n, line in enumerate(read_list(path), 1):
        parts = line.split()
        if len(parts) != 4:
            raise ValueError(f"{path}: entry {n} has {len(parts)} fields, expected "
                             f"NAME TOP CLK_NS PARAMS: {line!r}")
        name, top, clk, params = parts
        try:
            clk_ns = float(clk)
        except ValueError:
            raise ValueError(f"{path}: config {name}: CLK_NS {clk!r} is not a number") from None
        pairs = []
        if params != "-":
            for item in params.split(","):
                if "=" not in item:
                    raise ValueError(f"{path}: config {name}: parameter {item!r} is not NAME=VALUE")
                k, v = item.split("=", 1)
                pairs.append((k.strip(), v.strip()))
        if any(name == c[0] for c in out):
            raise ValueError(f"{path}: config name {name} is used twice")
        out.append((name, top, clk_ns, pairs))
    return out


# ----------------------------------------------------------------------------
# Yosys
# ----------------------------------------------------------------------------
def yosys_version(exe):
    """'Yosys 0.33' style version string of the executable."""
    out = subprocess.run([exe, "-V"], capture_output=True, text=True).stdout
    m = re.search(r"Yosys\s+(\S+)", out)
    return "Yosys " + (m.group(1) if m else "unknown")


def command_help(exe, command):
    """Help text of a Yosys command, used to see which options this version has."""
    return subprocess.run([exe, "-h", command], capture_output=True, text=True).stdout


def quote(path):
    """A file name as a Yosys script argument."""
    return '"' + pathlib.Path(path).as_posix() + '"'


def build_script(files, top, params, flow, family, stat_name, synth_opts=()):
    """Yosys script for one configuration. flow is 'xilinx' or 'alm'.

    stat_name is a plain file name in the folder Yosys runs in: `tee` of Yosys
    0.33 keeps the quotes of a quoted path, so a path with spaces cannot be used.
    """
    lines = []
    for f in files:
        sv = " -sv" if str(f).endswith(".sv") else ""
        lines.append(f"read_verilog{sv} {quote(pathlib.Path(f).resolve())}")
    if params:
        sets = " ".join(f"-set {k} {v}" for k, v in params)
        lines.append(f"chparam {sets} {top}")
    if flow == "xilinx":
        lines.append(" ".join(["synth_xilinx", "-family", family, "-top", top, "-flatten",
                               *synth_opts]))
    else:
        lines.append(" ".join(["synth_intel_alm", "-family", family, "-top", top, *synth_opts]))
    lines.append(f"tee -o {stat_name} stat")
    return "\n".join(lines) + "\n"


def parse_stat(text, top=None):
    """Cell counts {type: count} from the text printed by the Yosys `stat` command.

    Two layouts exist. Up to Yosys 0.5x a cell line is '     LUT6      12';
    later versions print '       12   LUT6' (count first), optionally with
    area columns in between. If the design has several modules, the totals of
    the 'design hierarchy' section are used, else the section of `top`.
    """
    sections, name = {}, None
    for line in text.splitlines():
        m = re.match(r"^\s*===\s*(.+?)\s*===\s*$", line)
        if m:
            name = m.group(1)
            sections[name] = []
        elif name is not None:
            sections[name].append(line)
    if not sections:
        raise ValueError("no '=== module ===' section in the stat output")
    if "design hierarchy" in sections:
        body = sections["design hierarchy"]
    elif top is not None and top in sections:
        body = sections[top]
    else:
        body = sections[list(sections)[-1]]

    cells = {}
    ident = r"[A-Za-z_$\\][\w$\\.:\[\]=']*"
    for line in body:
        if ":" in line and "Number of" in line:
            continue
        m = re.match(rf"^\s+({ident})\s+(\d+)\s*$", line)            # old: name count
        if m:
            cells[m.group(1)] = cells.get(m.group(1), 0) + int(m.group(2))
            continue
        m = re.match(rf"^\s+(\d+)\s+(?:[-\d.eE+]+\s+)*({ident})\s*$", line)   # new: count name
        if m and m.group(2) not in ("wires", "cells", "ports", "memories", "processes",
                                    "submodules"):
            cells[m.group(2)] = cells.get(m.group(2), 0) + int(m.group(1))
    return cells


def summarise_xilinx(cells):
    """Primitive counts of a synth_xilinx netlist, as CSV fields."""
    lut = {k: cells.get(f"LUT{k}", 0) for k in range(1, 7)}
    lut[1] += cells.get("INV", 0)                  # a lone inverter costs a LUT
    srl = sum(cells.get(c, 0) for c in SRL_CELLS)
    lutram = sum(cells.get(c, 0) * n for c, n in LUTRAM_LUTS.items()) + srl
    carry4, carry8 = cells.get("CARRY4", 0), cells.get("CARRY8", 0)
    ramb18 = sum(v for c, v in cells.items() if c.startswith("RAMB18"))
    ramb36 = sum(v for c, v in cells.items() if c.startswith("RAMB36"))
    bram = ramb36 + ramb18 / 2
    return {
        "lut": sum(lut.values()) + lutram,
        "lutram": lutram,
        "ff": sum(v for c, v in cells.items() if FF_RE.match(c)),
        "carry": carry8 + (carry4 + 1) // 2,
        "bram": int(bram) if bram == int(bram) else bram,
        "dsp": sum(v for c, v in cells.items() if c.startswith("DSP48")),
        **{f"lut{k}": v for k, v in lut.items()},
        "muxf": sum(v for c, v in cells.items() if re.match(r"^MUXF\d$", c)),
        "srl": srl,
        "carry4": carry4, "carry8": carry8,
        "ramb18": ramb18, "ramb36": ramb36,
        "uram": cells.get("URAM288", 0),
    }


def summarise_alm(cells):
    """Primitive counts of a synth_intel_alm netlist, as CSV fields."""
    alut = {k: cells.get(f"MISTRAL_ALUT{k}", 0) for k in range(2, 7)}
    return {
        "alut": sum(alut.values()) + cells.get("MISTRAL_NOT", 0),
        "alut_arith": cells.get("MISTRAL_ALUT_ARITH", 0),
        "ff": cells.get("MISTRAL_FF", 0),
        "m10k": cells.get("MISTRAL_M10K", 0),
        "mlab": cells.get("MISTRAL_MLAB", 0),
        "dsp": sum(v for c, v in cells.items() if c.startswith("MISTRAL_MUL")),
        **{f"alut{k}": v for k, v in alut.items()},
        "alut_not": cells.get("MISTRAL_NOT", 0),
    }


def run_config(exe, files, cfg, flow, family, run_dir, synth_opts, timeout):
    """Synthesize one configuration. Returns (cells, error message or None)."""
    name, top, _clk, params = cfg
    run_dir = pathlib.Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    stat_path = run_dir / "stat.txt"
    if stat_path.exists():
        stat_path.unlink()
    script = run_dir / "run.ys"
    script.write_text(build_script(files, top, params, flow, family, stat_path.name, synth_opts),
                      encoding="utf-8", newline="\n")
    # A private temporary folder for each run: Yosys hands the logic to ABC
    # through temporary files, and parallel runs must not share them.
    tmp = run_dir / "tmp"
    tmp.mkdir(exist_ok=True)
    env = dict(os.environ, TMPDIR=str(tmp), TMP=str(tmp), TEMP=str(tmp))
    try:
        p = subprocess.run([exe, "-q", "-l", str(run_dir / "yosys.log"), "-s", str(script)],
                           capture_output=True, text=True, timeout=timeout, env=env,
                           cwd=run_dir)
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout} s"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if p.returncode != 0 or not stat_path.exists():
        msg = (p.stderr or p.stdout).strip().splitlines()
        return None, (msg[-1] if msg else f"yosys exit code {p.returncode}")
    try:
        return parse_stat(stat_path.read_text(encoding="utf-8", errors="replace"), top), None
    except ValueError as e:
        return None, str(e)


def write_csv(path, columns, rows):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Yosys PPA estimate for every configuration of a config list.")
    ap.add_argument("--root", type=pathlib.Path, default=ROOT,
                    help="repository root that the RTL paths are relative to")
    ap.add_argument("--files", type=pathlib.Path, help="file list (default <root>/ppa/files.txt)")
    ap.add_argument("--configs", type=pathlib.Path,
                    help="config list (default <root>/ppa/configs.txt)")
    ap.add_argument("--out", type=pathlib.Path,
                    help="output CSV (default <root>/ppa/results/ppa_yosys.csv)")
    ap.add_argument("--runs", type=pathlib.Path, help="run folder (default <root>/ppa/runs)")
    ap.add_argument("--family", default="xcup",
                    help="synth_xilinx family: xcup (default), xcu, xc7, ...")
    ap.add_argument("--alm", action="store_true",
                    help="also run synth_intel_alm and write <out stem>_alm.csv")
    ap.add_argument("--alm-family", default="cyclonev", help="synth_intel_alm family")
    ap.add_argument("--only", nargs="+", metavar="NAME", help="run only these configurations")
    ap.add_argument("--yosys", default=os.environ.get("YOSYS", "yosys"), help="Yosys executable")
    ap.add_argument("-j", "--jobs", type=int, default=min(4, os.cpu_count() or 1),
                    help="configurations to run in parallel")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per configuration")
    a = ap.parse_args(argv)

    root = a.root.resolve()
    files_txt = a.files or root / "ppa" / "files.txt"
    configs_txt = a.configs or root / "ppa" / "configs.txt"
    out_csv = a.out or root / "ppa" / "results" / "ppa_yosys.csv"
    runs = (a.runs or root / "ppa" / "runs").resolve()      # absolute: used inside the scripts

    exe = shutil.which(a.yosys)
    if not exe:
        print(f"run_yosys: '{a.yosys}' not found on PATH", file=sys.stderr)
        return 2
    try:
        files = [root / f for f in read_list(files_txt)]
        configs = read_configs(configs_txt)
    except (OSError, ValueError) as e:
        print(f"run_yosys: {e}", file=sys.stderr)
        return 2
    missing = [str(f) for f in files if not f.is_file()]
    if missing:
        print("run_yosys: missing RTL files: " + ", ".join(missing), file=sys.stderr)
        return 2
    if a.only:
        unknown = sorted(set(a.only) - {c[0] for c in configs})
        if unknown:
            print("run_yosys: unknown configurations: " + ", ".join(unknown), file=sys.stderr)
            return 2
        configs = [c for c in configs if c[0] in a.only]

    tool = yosys_version(exe)
    # The block is synthesized out of context, like the vendor flows: no I/O
    # buffers and no clock buffer, where this Yosys version has the options.
    xhelp = command_help(exe, "synth_xilinx")
    xopts = [o for o in ("-noiopad", "-noclkbuf") if o in xhelp]
    flows = [("xilinx", a.family, xopts, XILINX_COLUMNS, summarise_xilinx, out_csv)]
    if a.alm:
        ahelp = command_help(exe, "synth_intel_alm")
        aopts = [o for o in ("-noiopad", "-noclkbuf") if o in ahelp]
        alm_csv = out_csv.with_name(out_csv.stem + "_alm" + out_csv.suffix)
        flows.append(("alm", a.alm_family, aopts, ALM_COLUMNS, summarise_alm, alm_csv))

    failures = 0
    for flow, family, opts, columns, summarise, csv_path in flows:
        sub = "yosys" if flow == "xilinx" else "yosys_alm"
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, a.jobs)) as pool:
            jobs = [pool.submit(run_config, exe, files, cfg, flow, family,
                                runs / cfg[0] / sub, opts, a.timeout) for cfg in configs]
            results = [j.result() for j in jobs]
        rows = []
        for cfg, (cells, err) in zip(configs, results):
            if err:
                failures += 1
                print(f"[FAIL] {flow} {cfg[0]}: {err}", file=sys.stderr)
                continue
            row = {"config": cfg[0], "tool": tool, "family": family, **summarise(cells)}
            rows.append(row)
            brief = ", ".join(f"{k}={row[k]}" for k in columns[3:9])
            print(f"[ ok ] {flow} {cfg[0]}: {brief}")
        if rows:
            write_csv(csv_path, columns, rows)
            print(f"{csv_path}: {len(rows)} rows ({tool}, {family})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
