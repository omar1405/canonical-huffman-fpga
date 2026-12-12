import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CommandLineTests(unittest.TestCase):
    def test_table_and_file_round_trip(self):
        source_data = b"ABACADABRA\0\xff" * 17 + b"CADABRA"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.bin"
            table = root / "table.json"
            payload = root / "payload.bin"
            restored = root / "restored.bin"
            source.write_bytes(source_data)
            command = [sys.executable, "-m", "huffman"]
            subprocess.run([*command, "table", source, table, "--max-bits", "4"], check=True)
            lengths = json.loads(table.read_text(encoding="utf-8"))
            self.assertEqual(len(lengths), 256)
            self.assertLessEqual(max(lengths), 4)

            for streams in (1, 4):
                with self.subTest(streams=streams):
                    subprocess.run(
                        [*command, "encode", source, table, payload, "--streams", str(streams)],
                        check=True,
                    )
                    sidecar = payload.with_name(payload.name + ".bits.json")
                    metadata = json.loads(sidecar.read_text(encoding="utf-8"))
                    counts = metadata["bit_counts"]
                    self.assertEqual(len(counts), streams)
                    self.assertEqual(sum(counts), sum(lengths[symbol] for symbol in source_data))
                    self.assertEqual(payload.stat().st_size, sum((count + 7) // 8 for count in counts))
                    subprocess.run([*command, "decode", payload, table, restored], check=True)
                    self.assertEqual(restored.read_bytes(), source_data)


if __name__ == "__main__":
    unittest.main()
