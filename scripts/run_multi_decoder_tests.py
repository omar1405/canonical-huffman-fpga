#!/usr/bin/env python3
"""Exercise the multi-stream Huffman decoder against the Python reference model."""

import argparse
import random
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from huffman import canonical_codes, code_lengths, decode_striped, encode_striped  # noqa: E402


@dataclass(frozen=True)
class Config:
    symbol_width: int
    max_length: int
    word_width: int
    streams: int


class Vectors:
    def __init__(self, config):
        self.config = config
        self.len_cmd_width = (config.max_length.bit_length() + config.max_length
                              + 2 * config.symbol_width + 1)
        self.cfg, self.words, self.expected, self.segments = [], [], [], []
        self.symbols = 0

    @property
    def segment(self):
        return len(self.segments)

    def table(self, codes):
        """Start a segment: the decoder tables of `codes`."""
        if self.cfg or self.words:
            self.segments.append(len(self.expected))
        sw, ml = self.config.symbol_width, self.config.max_length
        by_length = {}
        for ordinal, symbol in enumerate(sorted(codes, key=lambda s: (codes[s][1], s))):
            code, length = codes[symbol]
            by_length.setdefault(length, []).append((code, ordinal))
            self._cfg(1, (ordinal << sw) | symbol)
        for length in range(1, ml + 1):
            entries = by_length.get(length, [])
            code, ordinal = entries[0] if entries else (0, 0)
            row = (((length << ml) | code) << sw) | ordinal
            self._cfg(0, (row << (sw + 1)) | len(entries))

    def _cfg(self, kind, payload):
        self.cfg.append((((self.segment << 1) | kind) << self.len_cmd_width) | payload)

    def stream_words(self, stream, bits):
        """Words of one stream of one block; `bits` is a string of 0 and 1."""
        width = self.config.word_width
        chunks = [bits[i:i + width] for i in range(0, len(bits), width)] or [""]
        for index, chunk in enumerate(chunks):
            head = (self.segment << 8) | stream
            head = (head << 1) | (index == len(chunks) - 1)
            head = (head << width.bit_length()) | len(chunk)
            self.words.append((head << width) | int(chunk.ljust(width, "1"), 2))

    def beat(self, symbols, *, last, consecutive=False):
        n, sw = self.config.streams, self.config.symbol_width
        value = (int(consecutive) << 2) | int(last)                 # any = 0, error = 0
        value = (value << n) | ((1 << len(symbols)) - 1)
        packed = 0
        for lane, symbol in enumerate(symbols):
            packed |= symbol << (lane * sw)
        self.expected.append((value << (n * sw)) | packed)
        self.symbols += len(symbols)

    def failed_block(self):
        n, sw = self.config.streams, self.config.symbol_width
        self.expected.append(1 << (3 + n + n * sw))

    def block(self, data, codes, *, consecutive=False):
        """A valid block: stripe, encode, and the beats the decoder must return."""
        n = self.config.streams
        streams = encode_striped(data, codes, n)
        assert decode_striped(streams, codes) == list(data)
        for index, (payload, count) in enumerate(streams):
            self.stream_words(index, "".join(f"{byte:08b}" for byte in payload)[:count])
        rows = [list(data[i:i + n]) for i in range(0, len(data), n)] or [[]]
        for index, row in enumerate(rows):
            self.beat(row, last=index == len(rows) - 1, consecutive=consecutive and index > 0)

    def raw_block(self, per_stream_symbols, codes, *, cut=None):
        """A block that must fail: any symbols per stream; `cut` = (stream, bits
        to drop from its end)."""
        for index, symbols in enumerate(per_stream_symbols):
            bits = "".join(f"{codes[s][0]:0{codes[s][1]}b}" for s in symbols)
            if cut and cut[0] == index:
                bits = bits[:len(bits) - cut[1]]
            self.stream_words(index, bits)
        self.failed_block()

    def finish(self):
        self.segments.append(len(self.expected))


def make_vectors(config, seed, fullrate):
    vectors = Vectors(config)
    rng = random.Random(seed)
    n = config.streams
    alphabet = min(1 << config.symbol_width, 111)
    weights = {symbol: 1 << min(alphabet - symbol, 24) for symbol in range(alphabet)}
    codes = canonical_codes(code_lengths(weights, config.max_length))
    population = list(weights)
    skew = [weights[s] ** 0.25 for s in population]

    vectors.table(codes)
    if fullrate:
        for size in (64 * n, 301 * n + n // 2):
            vectors.block(rng.choices(population, skew, k=size), codes, consecutive=True)
        vectors.finish()
        return vectors

    for size in (0, 1, 2, n - 1, n, n + 1, 2 * n, 2 * n + 1, 27, 104, 191, 3 * n, 0, 5):
        vectors.block(rng.choices(population, skew, k=max(size, 0)), codes)

    # every symbol of a full alphabet with equal code lengths
    full = range(1 << config.symbol_width)
    equal = canonical_codes(code_lengths(dict.fromkeys(full, 1), config.max_length))
    vectors.table(equal)
    vectors.block(list(full), equal)
    vectors.block([rng.randrange(1 << config.symbol_width) for _ in range(77)], equal)

    # failed blocks, each followed by a valid one
    vectors.table(codes)
    some = lambda k: rng.choices(population, skew, k=k)       # noqa: E731
    if n > 1:
        # stream 1 holds more symbols than stream 0
        vectors.raw_block([some(2)] + [some(4)] + [some(2) for _ in range(n - 2)], codes)
        vectors.block(some(3 * n + 1), codes)
        # the last stream is two symbols short
        vectors.raw_block([some(5) for _ in range(n - 1)] + [some(3)], codes)
        vectors.block(some(n), codes)
    # one stream loses the end of its last code
    longest = max(codes, key=lambda s: codes[s][1])
    vectors.raw_block([some(6) + [longest] for _ in range(n)], codes, cut=(n - 1, 1))
    vectors.block(some(4 * n + 3), codes)
    vectors.block([], codes)
    vectors.finish()
    return vectors


def run(config, build, seed, *, fullrate=False):
    pattern = "rate" if fullrate else "stalls"
    tag = (f"s{config.symbol_width}_l{config.max_length}_w{config.word_width}"
           f"_n{config.streams}_{pattern}")
    vectors = make_vectors(config, seed, fullrate)
    files = {"cfg": vectors.cfg, "words": vectors.words, "expected": vectors.expected,
             "segments": vectors.segments}
    paths = {name: build / f"{tag}.{name}" for name in files}
    for name, values in files.items():
        paths[name].write_text("".join(f"{value:x}\n" for value in values), encoding="ascii")
    vvp = build / f"{tag}.vvp"
    params = {"SYM_W": config.symbol_width, "MAXLEN": config.max_length, "W": config.word_width,
              "STREAMS": config.streams}
    overrides = [f"-Ptb_huff_decoder_multi.{name}={value}" for name, value in params.items()]
    subprocess.run(
        [shutil.which("iverilog") or "iverilog", "-g2005", "-s", "tb_huff_decoder_multi", *overrides,
         "-o", str(vvp), "rtl/huff_decoder.v", "rtl/huff_decoder_multi.v", "tb/tb_huff_decoder_multi.v"],
        cwd=ROOT, check=True,
    )
    gap, stall = (0, 0) if fullrate else (25, 50)
    simulation = subprocess.run(
        [shutil.which("vvp") or "vvp", "-n", str(vvp)]
        + [f"+{name}={path.as_posix()}" for name, path in paths.items()]
        + [f"+cfg_count={len(vectors.cfg)}", f"+word_count={len(vectors.words)}",
           f"+output_count={len(vectors.expected)}", f"+segment_count={len(vectors.segments)}",
           f"+seed={seed}", f"+gap={gap}", f"+stall={stall}"],
        cwd=ROOT, capture_output=True, text=True,
    )
    print(f"{tag}: {simulation.stdout.strip()}", flush=True)
    if simulation.returncode or "PASS:" not in simulation.stdout or "FAIL:" in simulation.stdout:
        raise RuntimeError(f"{tag}: simulation failed {simulation.stderr}")
    return vectors.symbols


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--build", type=Path, default=ROOT / "build" / "decoder_multi")
    args = parser.parse_args()
    build = args.build.resolve()
    build.mkdir(parents=True, exist_ok=True)

    configurations = [Config(8, 12, 64, 4), Config(8, 12, 64, 1), Config(8, 12, 16, 2), Config(5, 8, 7, 3),
                      Config(8, 12, 64, 8), Config(9, 15, 128, 4), Config(8, 12, 32, 5)]
    if args.quick:
        configurations = configurations[:2]
    cases = symbols = 0
    for index, config in enumerate(configurations):
        symbols += run(config, build, 52901 + index)
        cases += 1
        if config.word_width >= config.max_length:
            symbols += run(config, build, 51407 + index, fullrate=True)
            cases += 1
    print(f"{cases} multi-stream decoder RTL cases passed, {symbols} symbols compared")


if __name__ == "__main__":
    main()
