#!/usr/bin/env python3
"""Compare the encoder against the Python model with Icarus Verilog."""

import argparse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import random
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from huffman import canonical_codes, code_lengths, encode  # noqa: E402


@dataclass(frozen=True)
class Config:
    sym_width: int
    max_length: int
    lanes: int
    word_width: int


class Vectors:
    def __init__(self, config):
        self.config = config
        self.payload_width = max(config.lanes * config.sym_width,
                                 config.max_length + config.max_length.bit_length())
        self.commands = []
        self.words = []

    def command(self, kind, payload, *, keep=0, last=False, fullrate=False):
        control = (((kind << 1) | fullrate) << 1) | last
        control = (control << self.config.lanes) | keep
        self.commands.append((control << self.payload_width) | payload)

    def table(self, codes):
        length = self.config.max_length
        for symbol in range(1 << self.config.sym_width):
            code, size = codes.get(symbol, (0, 0))
            self.command(0, (size << length) | code)

    def packet(self, beats, codes, *, fullrate=False):
        symbols = []
        active_last = False
        for beat_idx, beat in enumerate(beats):
            payload = 0
            mask = 0
            take = []
            for lane, symbol in enumerate(beat):
                if symbol is not None:
                    payload |= symbol << (lane * self.config.sym_width)
                    mask |= 1 << lane
                    if symbol in codes:
                        take.append(symbol)
            symbols.extend(take)
            last = beat_idx == len(beats) - 1
            self.command(1, payload, keep=mask, last=last, fullrate=fullrate)
            if last:
                active_last = bool(take)
        encoded, count = encode(symbols, codes)
        bits = "".join(f"{byte:08b}" for byte in encoded)[:count]
        width = self.config.word_width
        output = [bits[i:i + width] for i in range(0, count, width)]
        if not output or (count % width == 0 and not active_last):
            output.append("")
        for i, word in enumerate(output):
            metadata = (int(i == len(output) - 1) << width.bit_length()) | len(word)
            data = int(word.ljust(width, "0"), 2)
            self.words.append((metadata << width) | data)

    def check_error(self, present):
        self.command(2, (len(self.words) << 1) | int(present))


def make_vectors(config, pattern, seed):
    rng = random.Random(seed)
    v = Vectors(config)
    alphabet = min(1 << config.sym_width, 145)
    freq = {i: 1 << min(alphabet - i, 26) for i in range(alphabet)}
    codes = canonical_codes(code_lengths(freq, config.max_length))
    longest = max(codes, key=lambda symbol: codes[symbol][1])
    lanes = config.lanes
    v.table(codes)
    if pattern == "fullrate":
        # At most one word of budget per input beat, including a full run
        # of maximum-length fields and repeated packet tails.
        v.packet([[longest] * lanes for _ in range(140)], codes, fullrate=True)
        for length in range(1, 22):
            v.packet([[rng.randrange(alphabet) for _ in range(lanes)]
                      for _ in range(length)], codes, fullrate=True)
        v.packet([[None] * lanes], codes, fullrate=True)
    else:
        # Consecutive full lanes saturate narrow outputs and fill the buffer.
        v.packet([[longest] * lanes for _ in range(220)], codes)
        for length in (1, 2, 17, 33, 101):
            beats = [[rng.randrange(alphabet) if rng.random() < 0.72 else None
                      for _ in range(lanes)] for _ in range(length)]
            v.packet(beats, codes)
        v.packet([[None] * lanes], codes)

    reloaded = canonical_codes(code_lengths(Counter({1: 999}), config.max_length))
    v.table(reloaded)
    # Exactly a word of valid bits, then a closing beat with no data.
    v.packet([[1] + [None] * (lanes - 1)] * config.word_width
             + [[None] * lanes], reloaded)
    v.packet([[0] * lanes, [1] + [None] * (lanes - 1)], reloaded)
    v.check_error(True)
    v.check_error(False)
    if config.max_length < (1 << config.max_length.bit_length()) - 1:
        v.table({**reloaded, 0: (0, config.max_length + 1)})
        v.check_error(True)
        v.packet([[0] * lanes], reloaded)
        v.check_error(True)
        v.check_error(False)
    return v


def run(config, pattern, build, seed):
    tag = f"s{config.sym_width}_l{config.max_length}_n{config.lanes}_w{config.word_width}_{pattern}"
    vectors = make_vectors(config, pattern, seed)
    paths = {ext: build / f"{tag}.{ext}" for ext in ("cmd", "exp", "vvp")}
    paths["cmd"].write_text("".join(f"{cmd:x}\n" for cmd in vectors.commands), encoding="ascii")
    paths["exp"].write_text("".join(f"{word:x}\n" for word in vectors.words), encoding="ascii")
    rtl = (ROOT / "ppa/files.txt").read_text().splitlines()
    params = {
        "SYM_W": config.sym_width, "MAXLEN": config.max_length,
        "N": config.lanes, "W": config.word_width,
    }
    flags = [f"-Ptb_huff_encoder.{key}={value}" for key, value in params.items()]
    iverilog = shutil.which("iverilog")
    vvp = shutil.which("vvp")
    if iverilog is None or vvp is None:
        raise RuntimeError("Icarus Verilog and vvp are required")
    subprocess.run([iverilog, "-g2005", "-s", "tb_huff_encoder", *flags,
                    "-o", str(paths["vvp"]), *rtl, "tb/tb_huff_encoder.v"],
                   cwd=ROOT, check=True)
    gap, stall = (0, 0) if pattern == "fullrate" else (25, 60)
    sim = subprocess.run(
        [vvp, "-n", str(paths["vvp"]), f"+commands={paths['cmd'].as_posix()}",
         f"+expected={paths['exp'].as_posix()}", f"+command_count={len(vectors.commands)}",
         f"+word_count={len(vectors.words)}", f"+seed={seed}", f"+gap={gap}", f"+stall={stall}"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    print(f"{tag}: {sim.stdout.strip()}")
    if "PASS:" not in sim.stdout or "FAIL:" in sim.stdout:
        raise RuntimeError(f"{tag}: simulation failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--build", type=Path, default=ROOT / "build" / "encoder")
    options = parser.parse_args()
    build = options.build.resolve()
    build.mkdir(parents=True, exist_ok=True)
    configurations = [
        Config(8, 12, 1, 16), Config(5, 8, 2, 16), Config(8, 12, 4, 64),
        Config(8, 12, 8, 64), Config(8, 12, 8, 128), Config(9, 15, 8, 128),
    ]
    if options.quick:
        configurations = [configurations[2], configurations[3], configurations[4]]
    cases = 0
    for index, config in enumerate(configurations):
        run(config, "stalls", build, 49283 + index)
        cases += 1
        if config.lanes * config.max_length <= config.word_width:
            run(config, "fullrate", build, 49831 + index)
            cases += 1
    print(f"{cases} RTL cases passed")


if __name__ == "__main__":
    main()
