#!/usr/bin/env python3
"""Exercise the canonical Huffman decoder against the Python reference model."""

import argparse
import random
import shutil
import subprocess
import sys
from dataclasses import dataclass
from math import gcd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from huffman import canonical_codes, code_lengths, decode, encode  # noqa: E402


@dataclass(frozen=True)
class Config:
    symbol_width: int
    max_length: int
    word_width: int


class Vectors:
    def __init__(self, config):
        self.config = config
        self.payload_width = max(
            config.max_length.bit_length() + config.max_length + 2 * config.symbol_width + 1,
            config.word_width + config.word_width.bit_length() + 1,
        )
        self.commands = []
        self.expected = []

    def command(self, kind, payload):
        self.commands.append((kind << self.payload_width) | payload)

    def table(self, codes):
        sw = self.config.symbol_width
        by_length = {}
        for ordinal, symbol in enumerate(sorted(codes, key=lambda symbol: (codes[symbol][1], symbol))):
            code, length = codes[symbol]
            by_length.setdefault(length, []).append((code, ordinal))
            self.command(1, (ordinal << sw) | symbol)

        for length in range(1, self.config.max_length + 1):
            entries = by_length.get(length, [])
            code, ordinal = entries[0] if entries else (0, 0)
            row = (length << self.config.max_length) | code
            row = (row << sw) | ordinal
            self.command(0, (row << (sw + 1)) | len(entries))

    def word(self, data, bits, *, last):
        width = self.config.word_width
        metadata = (int(last) << width.bit_length()) | bits
        self.command(2, (metadata << width) | data)

    def words(self, stream, *, empty_close=False, pad_ones=False):
        width = self.config.word_width
        words = [stream[offset:offset + width] for offset in range(0, len(stream), width)]
        if empty_close and len(stream) % width:
            raise ValueError("the separate close requires full preceding words")
        if not words or empty_close:
            words.append("")
        for index, word in enumerate(words):
            data = int(word.ljust(width, "1" if pad_ones else "0"), 2)
            self.word(data, len(word), last=index == len(words) - 1)

    def output(self, symbol=0, *, last=False, has_symbol=True, error=False, consecutive=False):
        flags = (int(consecutive) << 3) | (int(last) << 2) | (int(has_symbol) << 1) | int(error)
        self.expected.append((flags << self.config.symbol_width) | symbol)

    def packet(self, data, codes, *, empty_close=False, pad_ones=False, consecutive=False):
        payload, count = encode(data, codes)
        stream = "".join(f"{byte:08b}" for byte in payload)[:count]
        self.words(stream, empty_close=empty_close, pad_ones=pad_ones)
        symbols = decode(payload, count, codes)
        if not symbols:
            self.output(last=True, has_symbol=False)
        for index, symbol in enumerate(symbols):
            self.output(symbol, last=index == len(symbols) - 1, consecutive=consecutive and index > 0)


def make_vectors(config, seed, fullrate):
    vectors = Vectors(config)
    rng = random.Random(seed)
    alphabet = min(1 << config.symbol_width, 111)
    weights = {symbol: 1 << min(alphabet - symbol, 24) for symbol in range(alphabet)}
    codes = canonical_codes(code_lengths(weights, config.max_length))
    vectors.table(codes)
    longest = max(codes, key=lambda symbol: codes[symbol][1])

    if fullrate:
        code_size = codes[longest][1]
        alignment = config.word_width // gcd(config.word_width, code_size)
        aligned_count = ((256 + alignment - 1) // alignment) * alignment
        vectors.packet([longest] * aligned_count, codes, empty_close=True, consecutive=True)
        vectors.packet([longest] * 301, codes, consecutive=True)
        return vectors

    for size in (0, 1, 2, 7, 27, 104, 191):
        data = [rng.randrange(alphabet) for _ in range(size)]
        vectors.packet(data, codes, pad_ones=True)
    vectors.packet([longest] * config.word_width, codes, empty_close=True)

    # Exercise a count that cannot fit in a SYM_W-bit register.
    full_alphabet = range(1 << config.symbol_width)
    equal_codes = canonical_codes(code_lengths(dict.fromkeys(full_alphabet, 1), config.max_length))
    vectors.table(equal_codes)
    vectors.packet(full_alphabet, equal_codes)

    incomplete = canonical_codes({1: 1, 2: 3})
    vectors.table(incomplete)
    vectors.words("10")
    vectors.output(last=True, has_symbol=False, error=True)

    # Decode the valid prefix and then drain invalid data before reporting the error.
    bad_length = config.word_width * (config.max_length // config.word_width + 3)
    vectors.words("0" + "1" * (bad_length - 1), empty_close=True)
    vectors.output(1)
    vectors.output(last=True, has_symbol=False, error=True)

    vectors.word(0, config.word_width - 1, last=False)
    vectors.word(0, 0, last=True)
    vectors.output(last=True, has_symbol=False, error=True)
    if config.word_width + 1 < 1 << config.word_width.bit_length():
        vectors.word(0, config.word_width + 1, last=True)
        vectors.output(last=True, has_symbol=False, error=True)

    vectors.packet([1, 2, 1, 1, 2], incomplete)
    vectors.table({})
    vectors.packet([], {})
    vectors.words("0")
    vectors.output(last=True, has_symbol=False, error=True)
    return vectors


def run(config, build, seed, *, fullrate=False):
    pattern = "rate" if fullrate else "stalls"
    tag = f"s{config.symbol_width}_l{config.max_length}_w{config.word_width}_{pattern}"
    vectors = make_vectors(config, seed, fullrate)
    paths = {suffix: build / f"{tag}.{suffix}" for suffix in ("cmd", "exp", "vvp")}
    paths["cmd"].write_text("".join(f"{command:x}\n" for command in vectors.commands), encoding="ascii")
    paths["exp"].write_text("".join(f"{output:x}\n" for output in vectors.expected), encoding="ascii")
    params = {"SYM_W": config.symbol_width, "MAXLEN": config.max_length, "W": config.word_width}
    overrides = [f"-Ptb_huff_decoder.{name}={value}" for name, value in params.items()]
    subprocess.run(
        [shutil.which("iverilog") or "iverilog", "-g2005", "-s", "tb_huff_decoder", *overrides, "-o", str(paths["vvp"]),
         "rtl/huff_decoder.v", "tb/tb_huff_decoder.v"],
        cwd=ROOT, check=True,
    )
    gap, stall = (0, 0) if fullrate else (25, 60)
    simulation = subprocess.run(
        [shutil.which("vvp") or "vvp", "-n", str(paths["vvp"]), f"+commands={paths['cmd'].as_posix()}",
         f"+expected={paths['exp'].as_posix()}", f"+command_count={len(vectors.commands)}",
         f"+output_count={len(vectors.expected)}", f"+seed={seed}", f"+gap={gap}", f"+stall={stall}"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    print(f"{tag}: {simulation.stdout.strip()}")
    if "PASS:" not in simulation.stdout or "FAIL:" in simulation.stdout:
        raise RuntimeError(f"{tag}: simulation failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--build", type=Path, default=ROOT / "build" / "decoder")
    args = parser.parse_args()
    build = args.build.resolve()
    build.mkdir(parents=True, exist_ok=True)

    configurations = [Config(5, 8, 1), Config(5, 8, 7), Config(8, 12, 12),
                      Config(8, 12, 64), Config(9, 15, 128)]
    if args.quick:
        configurations = configurations[3:4]
    cases = 0
    for index, config in enumerate(configurations):
        run(config, build, 36701 + index)
        cases += 1
        if config.word_width >= config.max_length:
            run(config, build, 35489 + index, fullrate=True)
            cases += 1
    print(f"{cases} decoder RTL cases passed")


if __name__ == "__main__":
    main()
