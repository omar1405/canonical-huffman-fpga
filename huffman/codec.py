"""Length-limited code construction and MSB-first bit packing."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from heapq import merge
from itertools import count


@dataclass(frozen=True)
class _Item:
    weight: int
    order: int
    symbol: int | None = None
    children: tuple[_Item, _Item] | None = None


def _validate_symbol(symbol: int) -> None:
    if type(symbol) is not int or symbol < 0:
        raise ValueError("symbols must be nonnegative integers")


def code_lengths(frequencies: Mapping[int, int], max_bits: int = 15) -> dict[int, int]:
    """Return optimal length-limited Huffman code lengths using package-merge.

    Zero frequencies are omitted. Equal weights use symbol order for leaves
    and creation order for packages. A one-symbol alphabet gets a one-bit code.
    """
    if type(max_bits) is not int or max_bits < 1:
        raise ValueError("max_bits must be a positive integer")

    active = []
    for symbol, frequency in frequencies.items():
        _validate_symbol(symbol)
        if type(frequency) is not int or frequency < 0:
            raise ValueError("frequencies must be nonnegative integers")
        if frequency:
            active.append((frequency, symbol))

    size = len(active)
    if size == 0:
        return {}
    if size == 1:
        return {active[0][1]: 1}
    if (size - 1).bit_length() > max_bits:
        raise ValueError("alphabet is too large for max_bits")

    order = count()
    leaves = [_Item(weight, next(order), symbol) for weight, symbol in sorted(active)]
    here = leaves
    # A full binary tree with size leaves has depth at most size - 1.
    for _ in range(1, min(max_bits, size - 1)):
        paired = iter(here)
        packages = [
            _Item(left.weight + right.weight, next(order), children=(left, right))
            for left, right in zip(paired, paired)
        ]
        here = list(merge(leaves, packages, key=lambda item: (item.weight, item.order)))

    # An occurrence of a symbol in an unpacked selection adds one bit to its code.
    lengths = {symbol: 0 for _, symbol in sorted(active, key=lambda pair: pair[1])}
    selected = here[: 2 * size - 2]
    while selected:
        item = selected.pop()
        if item.children is None:
            lengths[item.symbol] += 1
        else:
            selected.extend(item.children)
    return lengths


def canonical_codes(lengths: Mapping[int, int]) -> dict[int, tuple[int, int]]:
    """Return right-aligned (code, length) pairs, ordered by length and symbol."""
    order = []
    for symbol, length in lengths.items():
        _validate_symbol(symbol)
        if type(length) is not int or length < 1:
            raise ValueError("code lengths must be positive integers")
        order.append((length, symbol))

    codes = {}
    code = 0
    previous_length = 0
    for length, symbol in sorted(order):
        code <<= length - previous_length
        if code.bit_length() > length:
            raise ValueError("code lengths exceed the available prefix space")
        codes[symbol] = (code, length)
        code += 1
        previous_length = length
    return codes


def _decode_entries(
    codes: Mapping[int, tuple[int, int]],
) -> tuple[dict[tuple[int, int], int], set[tuple[int, int]]]:
    symbols = {}
    prefixes = set()
    for symbol, entry in codes.items():
        _validate_symbol(symbol)
        if not isinstance(entry, tuple) or len(entry) != 2:
            raise ValueError("every code must be a (code, length) pair")
        code, length = entry
        if type(length) is not int or length < 1:
            raise ValueError("code lengths must be positive integers")
        if type(code) is not int or code < 0 or code.bit_length() > length:
            raise ValueError("code does not fit its length")
        key = (length, code)
        if key in symbols:
            raise ValueError("duplicate code")
        symbols[key] = symbol
        for prefix_length in range(1, length):
            prefixes.add((prefix_length, code >> (length - prefix_length)))
    if symbols.keys() & prefixes:
        raise ValueError("codes must be prefix-free")
    return symbols, prefixes


def encode(
    data: Iterable[int], codes: Mapping[int, tuple[int, int]],
) -> tuple[bytes, int]:
    """Pack a symbol stream MSB-first and return (payload, valid bit count)."""
    _decode_entries(codes)
    return _encode(data, codes)


def _encode(
    data: Iterable[int], codes: Mapping[int, tuple[int, int]],
) -> tuple[bytes, int]:
    payload = bytearray()
    bit_count = 0
    pending = 0
    pending_bits = 0
    for symbol in data:
        _validate_symbol(symbol)
        try:
            code, length = codes[symbol]
        except KeyError:
            raise ValueError(f"symbol {symbol} is absent from the code table") from None
        pending = (pending << length) | code
        pending_bits += length
        bit_count += length
        while pending_bits >= 8:
            pending_bits -= 8
            payload.append(pending >> pending_bits)
            pending &= (1 << pending_bits) - 1
    if pending_bits:
        payload.append(pending << (8 - pending_bits))
    return bytes(payload), bit_count


def decode(
    payload: bytes, bit_count: int, codes: Mapping[int, tuple[int, int]],
) -> list[int]:
    """Decode exactly bit_count MSB-first bits and check zero byte padding."""
    symbols, prefixes = _decode_entries(codes)
    return _decode(payload, bit_count, symbols, prefixes)


def _decode(
    payload: bytes,
    bit_count: int,
    symbols: Mapping[tuple[int, int], int],
    prefixes: set[tuple[int, int]],
) -> list[int]:
    if type(bit_count) is not int or bit_count < 0:
        raise ValueError("bit_count must be a nonnegative integer")
    if len(payload) != (bit_count + 7) // 8:
        raise ValueError("payload length does not match bit_count")
    padding_bits = -bit_count % 8
    if padding_bits and payload[-1] & ((1 << padding_bits) - 1):
        raise ValueError("unused payload bits must be zero")

    output = []
    prefix = 0
    length = 0
    for byte_index, byte in enumerate(payload):
        valid_bits = min(8, bit_count - 8 * byte_index)
        for bit_index in range(7, 7 - valid_bits, -1):
            prefix = (prefix << 1) | ((byte >> bit_index) & 1)
            length += 1
            key = (length, prefix)
            symbol = symbols.get(key)
            if symbol is not None:
                output.append(symbol)
                prefix = 0
                length = 0
            elif key not in prefixes:
                raise ValueError("payload contains an invalid code")
    if length:
        raise ValueError("payload ends partway through a code")
    return output


def encode_striped(
    data: Iterable[int], codes: Mapping[int, tuple[int, int]], lanes: int,
) -> list[tuple[bytes, int]]:
    """Stripe consecutive symbols round-robin across independent bitstreams."""
    if type(lanes) is not int or lanes < 1:
        raise ValueError("lanes must be a positive integer")
    _decode_entries(codes)
    stripes = [[] for _ in range(lanes)]
    for index, symbol in enumerate(data):
        stripes[index % lanes].append(symbol)
    return [_encode(stripe, codes) for stripe in stripes]


def decode_striped(
    streams: Iterable[tuple[bytes, int]], codes: Mapping[int, tuple[int, int]],
) -> list[int]:
    """Decode the independent streams and restore the round-robin symbol order."""
    symbols, prefixes = _decode_entries(codes)
    stripes = [_decode(payload, count, symbols, prefixes) for payload, count in streams]
    if not stripes:
        raise ValueError("at least one stripe is required")
    total = sum(map(len, stripes))
    base, extra = divmod(total, len(stripes))
    for index, stripe in enumerate(stripes):
        if len(stripe) != base + (index < extra):
            raise ValueError("stripes cannot represent a round-robin sequence")
    output = []
    for column in zip(*stripes):
        output.extend(column)
    output.extend(stripe[-1] for stripe in stripes[:extra])
    return output
