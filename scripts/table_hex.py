#!/usr/bin/env python3
"""Translate a canonical length table into encoder and decoder configuration files."""

import argparse
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from huffman import canonical_codes  # noqa: E402


def encoder_words(lengths, max_length):
    """Pack `{length, code}` for each symbol, including absent symbols."""
    codes = canonical_codes({symbol: length for symbol, length in enumerate(lengths) if length})
    return [(length << max_length) | code
            for code, length in (codes.get(symbol, (0, 0)) for symbol in range(len(lengths)))]


def decoder_entries(lengths, max_length):
    """Return length intervals and symbols in canonical ordinal order."""
    codes = canonical_codes({symbol: length for symbol, length in enumerate(lengths) if length})
    first_codes = {}
    first_symbols = {}
    counts = {}
    ordered_symbols = []
    for ordinal, (symbol, (code, length)) in enumerate(codes.items()):
        first_codes.setdefault(length, code)
        first_symbols.setdefault(length, ordinal)
        counts[length] = counts.get(length, 0) + 1
        ordered_symbols.append(symbol)
    intervals = [(length, first_codes.get(length, 0), first_symbols.get(length, 0),
                  counts.get(length, 0)) for length in range(1, max_length + 1)]
    return intervals, ordered_symbols


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lengths", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sym-width", type=int, default=8)
    parser.add_argument("--max-length", type=int, default=12)
    parser.add_argument("--decoder-prefix", type=Path,
                        help="also write PREFIX-lengths.csv and PREFIX-symbols.hex")
    args = parser.parse_args()
    if args.sym_width < 1 or not 8 <= args.max_length <= 15:
        parser.error("expected positive symbol width and maximum code length in 8..15")
    try:
        lengths = json.loads(args.lengths.read_text(encoding="utf-8"))
        if not isinstance(lengths, list) or len(lengths) != 1 << args.sym_width:
            raise ValueError("lengths must list one integer per symbol")
        if any(type(length) is not int or not 0 <= length <= args.max_length for length in lengths):
            raise ValueError("code length out of range")
        words = encoder_words(lengths, args.max_length)
        digits = (args.max_length + args.max_length.bit_length() + 3) // 4
        args.output.write_text("".join(f"{word:0{digits}x}\n" for word in words), encoding="ascii")
        if args.decoder_prefix is not None:
            intervals, symbols = decoder_entries(lengths, args.max_length)
            intervals_path = args.decoder_prefix.with_name(args.decoder_prefix.name + "-lengths.csv")
            symbols_path = args.decoder_prefix.with_name(args.decoder_prefix.name + "-symbols.hex")
            with intervals_path.open("w", encoding="ascii", newline="") as output:
                writer = csv.writer(output, lineterminator="\n")
                writer.writerow(("length", "first_code", "first_symbol", "count"))
                writer.writerows(intervals)
            symbol_digits = (args.sym_width + 3) // 4
            symbols_path.write_text("".join(f"{symbol:0{symbol_digits}x}\n" for symbol in symbols),
                                    encoding="ascii")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
