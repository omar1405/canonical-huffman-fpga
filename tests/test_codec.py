import random
import unittest
from collections import Counter
from itertools import product

from huffman import canonical_codes, code_lengths, decode, decode_striped, encode, encode_striped


class CodeLengthsTests(unittest.TestCase):
    def test_package_merge_matches_exhaustive_optimum(self):
        for size in range(2, 6):
            for max_bits in range((size - 1).bit_length(), 4):
                feasible = [
                    lengths
                    for lengths in product(range(1, max_bits + 1), repeat=size)
                    if sum(1 << (max_bits - length) for length in lengths) <= 1 << max_bits
                ]
                for weights in product(range(1, 4), repeat=size):
                    lengths = code_lengths(dict(enumerate(weights)), max_bits)
                    expected = min(
                        sum(weight * length for weight, length in zip(weights, candidate))
                        for candidate in feasible
                    )
                    actual = sum(weights[symbol] * length for symbol, length in lengths.items())
                    self.assertEqual(actual, expected, (weights, max_bits, lengths))
                    self.assertEqual(len(canonical_codes(lengths)), size)

    def test_limit_binds_for_a_skewed_alphabet(self):
        weights = {symbol: 1 << symbol for symbol in range(24)}
        unrestricted = code_lengths(weights, 24)
        limited = code_lengths(weights, 6)
        self.assertGreater(max(unrestricted.values()), 6)
        self.assertEqual(max(limited.values()), 6)
        self.assertEqual(sum(1 << (6 - length) for length in limited.values()), 64)
        self.assertEqual(limited, code_lengths(dict(reversed(list(weights.items()))), 6))

    def test_equal_weight_alphabet_and_deterministic_ties(self):
        self.assertEqual(code_lengths(dict.fromkeys(range(256), 1), 8), dict.fromkeys(range(256), 8))
        ties = {7: 1, 3: 1, 8: 1}
        self.assertEqual(code_lengths(ties, 2), {3: 2, 7: 2, 8: 1})

    def test_empty_and_single_symbol_alphabets(self):
        self.assertEqual(code_lengths({}, 1), {})
        self.assertEqual(code_lengths({4: 0}, 1), {})
        self.assertEqual(code_lengths({4: 0, 7: 15}, 1), {7: 1})

    def test_invalid_frequencies_and_limits(self):
        cases = [({0: 1}, 0), ({0: -1}, 8), ({-1: 1}, 8), ({0: 0.5}, 8), ({0: 1, 1: 1, 2: 1}, 1)]
        for frequencies, limit in cases:
            with self.subTest(frequencies=frequencies, limit=limit), self.assertRaises(ValueError):
                code_lengths(frequencies, limit)

    def test_rejects_invalid_length_tables(self):
        for lengths in ({0: 0}, {0: 1, 1: 1, 2: 1}, {-1: 2}):
            with self.subTest(lengths=lengths), self.assertRaises(ValueError):
                canonical_codes(lengths)


class BitstreamTests(unittest.TestCase):
    def test_canonical_order_and_known_msb_first_bytes(self):
        codes = canonical_codes({68: 3, 66: 2, 65: 1, 67: 3})
        self.assertEqual(codes, {65: (0, 1), 66: (2, 2), 67: (6, 3), 68: (7, 3)})
        payload, bits = encode(b"ABCDA", codes)
        self.assertEqual((payload, bits), (b"\x5b\x80", 10))
        self.assertEqual(bytes(decode(payload, bits, codes)), b"ABCDA")

    def test_empty_and_single_symbol_streams(self):
        self.assertEqual(encode([], {}), (b"", 0))
        self.assertEqual(decode(b"", 0, {}), [])
        codes = canonical_codes({17: 1})
        payload, bits = encode([17] * 13, codes)
        self.assertEqual((payload, bits), (b"\x00\x00", 13))
        self.assertEqual(decode(payload, bits, codes), [17] * 13)

    def test_single_and_striped_round_trips(self):
        generator = random.Random(57)
        data = [generator.randrange(256) for _ in range(1003)]
        codes = canonical_codes(code_lengths(Counter(data), 10))
        self.assertEqual(decode(*encode(iter(data), codes), codes), data)
        for lanes in (1, 2, 4, 8):
            stripes = encode_striped(iter(data), codes, lanes)
            self.assertEqual(stripes, [encode(data[index::lanes], codes) for index in range(lanes)])
            self.assertEqual(decode_striped(stripes, codes), data)
        self.assertEqual(decode_striped(encode_striped(data[:2], codes, 8), codes), data[:2])
        self.assertEqual(decode_striped(encode_striped([], {}, 4), {}), [])

    def test_rejects_malformed_streams(self):
        codes = canonical_codes({0: 1, 1: 2})
        cases = [
            (b"", -1),          # negative count
            (b"", 1),           # missing payload
            (b"\x00", 0),      # surplus payload
            (b"\x01", 1),      # nonzero padding
            (b"\x80", 1),      # prefix without its last bit
            (b"\xc0", 2),      # nonexistent code 11
        ]
        for payload, bits in cases:
            with self.subTest(payload=payload, bits=bits), self.assertRaises(ValueError):
                decode(payload, bits, codes)
        with self.assertRaises(ValueError):
            encode([2], codes)
        with self.assertRaises(ValueError):
            encode_striped([], codes, 0)
        with self.assertRaises(ValueError):
            decode_striped([], codes)
        with self.assertRaises(ValueError):
            decode_striped([(b"", 0), (b"\x00", 1)], codes)

    def test_rejects_ambiguous_or_out_of_range_codes(self):
        tables = ({0: (0, 1), 1: (0, 1)}, {0: (0, 1), 1: (1, 2)}, {0: (4, 2)})
        for codes in tables:
            with self.subTest(codes=codes):
                with self.assertRaises(ValueError):
                    encode([], codes)
                with self.assertRaises(ValueError):
                    decode(b"", 0, codes)


if __name__ == "__main__":
    unittest.main()
