"""Generate a byte-symbol table or round-trip a file through the reference model."""

import argparse
import json
from collections import Counter
from pathlib import Path

from .codec import canonical_codes, code_lengths, decode_striped, encode, encode_striped


def _sidecar(payload: Path) -> Path:
    return payload.with_name(payload.name + ".bits.json")


def _read_table(table: Path) -> dict[int, tuple[int, int]]:
    lengths = json.loads(table.read_text(encoding="utf-8"))
    if not isinstance(lengths, list) or len(lengths) != 256:
        raise ValueError("a table must list exactly 256 byte-symbol code lengths")
    if any(type(length) is not int or not 0 <= length <= 255 for length in lengths):
        raise ValueError("byte-symbol code lengths must be integers from 0 through 255")
    return canonical_codes({symbol: length for symbol, length in enumerate(lengths) if length})


def _read_streams(payload: Path) -> list[tuple[bytes, int]]:
    data = payload.read_bytes()
    metadata = json.loads(_sidecar(payload).read_text(encoding="utf-8"))
    if not isinstance(metadata, dict):
        raise ValueError("the sidecar must contain a bit_counts list")
    bit_counts = metadata.get("bit_counts")
    if not isinstance(bit_counts, list) or not bit_counts:
        raise ValueError("the sidecar must contain a nonempty bit_counts list")

    streams = []
    offset = 0
    for bits in bit_counts:
        if type(bits) is not int or bits < 0:
            raise ValueError("sidecar bit counts must be nonnegative integers")
        end = offset + (bits + 7) // 8
        streams.append((data[offset:end], bits))
        offset = end
    if offset != len(data):
        raise ValueError("payload size does not match the sidecar bit counts")
    return streams


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    table = commands.add_parser("table", help="build a canonical table from a file")
    table.add_argument("input", type=Path)
    table.add_argument("table", type=Path)
    table.add_argument("--max-bits", type=int, default=15)
    for command in ("encode", "decode"):
        subparser = commands.add_parser(command, help=f"{command} a file with an existing table")
        subparser.add_argument("input", type=Path)
        subparser.add_argument("table", type=Path)
        subparser.add_argument("output", type=Path)
        if command == "encode":
            subparser.add_argument("--streams", type=int, default=1)

    args = parser.parse_args()
    try:
        if args.command == "table":
            lengths = code_lengths(Counter(args.input.read_bytes()), args.max_bits)
            table_data = [lengths.get(symbol, 0) for symbol in range(256)]
            args.table.write_text(json.dumps(table_data) + "\n", encoding="utf-8")
        elif args.command == "encode":
            codes = _read_table(args.table)
            data = args.input.read_bytes()
            if args.streams == 1:
                streams = [encode(data, codes)]
            else:
                streams = encode_striped(data, codes, args.streams)
            args.output.write_bytes(b"".join(payload for payload, _ in streams))
            sidecar = {"bit_counts": [bits for _, bits in streams]}
            _sidecar(args.output).write_text(json.dumps(sidecar) + "\n", encoding="utf-8")
        else:
            codes = _read_table(args.table)
            output = decode_striped(_read_streams(args.input), codes)
            args.output.write_bytes(bytes(output))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
