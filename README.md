# Canonical Huffman FPGA codec

[![CI](https://github.com/omar1405/canonical-huffman-fpga/actions/workflows/ci.yml/badge.svg)](https://github.com/omar1405/canonical-huffman-fpga/actions/workflows/ci.yml)
![Verilog-2005](https://img.shields.io/badge/Verilog-2005-257de0)
![MIT](https://img.shields.io/badge/license-MIT-green)

A parameterized canonical Huffman codec with a parallel encoder, a single-stream decoder, and a bit-exact Python reference. The software builds optimal length-limited tables with package-merge and supports byte-file round trips and independent round-robin streams.

![Parallel lookup and packing architecture](docs/img/encoder.png)

## Encoder interface

Every stream uses ready/valid handshakes at the rising edge. Hold a valid beat stable until accepted. Reset is synchronous and active high. It aborts buffered traffic and requires a complete table upload before the next packet.

| Signals | Meaning |
|---|---|
| `cfg_tdata`, `cfg_tvalid`, `cfg_tready` | Write one `{length, code}` entry per accepted beat. The code is right-aligned. Length zero marks an absent symbol. Upload all `2**SYM_W` entries in ascending symbol order. |
| `s_tdata`, `s_tkeep`, `s_tvalid`, `s_tready`, `s_tlast` | Lane 0 occupies the low `SYM_W` bits and comes first. Each keep bit enables its lane. Assert last on the beat that closes the packet. |
| `m_tdata`, `m_tvalid`, `m_tready`, `m_tlast`, `m_tvbits` | The first payload bit is the high bit of the first word. All nonfinal words are full. The final word gives the valid MSB count and is zero-padded. |
| `error`, `clear_error` | An active symbol with a missing or out-of-range length sets sticky error and emits no bits. An out-of-range configuration length also sets error. Discard the affected packet. Pulse clear to rearm. |

A new table can be loaded between input packets once the lookup stage drains. An encoded tail from the preceding table may still be queued on the output side. A completely empty packet emits one zero-bit final word. An empty closing beat can also emit a zero-bit final marker after an already completed full output word.

| Parameter | Default | Meaning |
|---|---:|---|
| `SYM_W` | 8 | Width of a symbol and table address |
| `MAXLEN` | 12 | Maximum code length, from 8 through 15 |
| `N` | 4 | Symbols per input beat. Sweeps use 1, 2, 4 and 8. |
| `W` | 64 | Output bits per word. Use a power of two of at least 2. |

## Throughput

Each lane has a synchronous table replica, so a full input beat launches parallel lookups on one edge. The lookup result enters the packer one cycle later when packer credit is available. With an empty FIFO and an always-ready sink, the first output word becomes valid eight clocks after the accepted beat that supplies its last bit or closes the packet.

A sink that accepts one `W`-bit word per clock can drain up to `W` bits per cycle. Full-rate input for every table needs `W >= N * MAXLEN`. The RTL regression sustained 372 consecutive input beats per full-rate case, including an eight-lane, 128-bit output case. The eight-lane, 64-bit output case intentionally fills the FIFO under maximum-length input and tests recovery.

![Average code length versus entropy for three synthetic distributions](docs/img/code_lengths.png)

## Decoder interface

The single-stream decoder maintains a `W + MAXLEN`-bit reservoir. Parallel canonical code-length comparisons locate the matching symbol ordinal. The reservoir can refill while a symbol is consumed, sustaining one symbol per clock when enough bits are available and the sink accepts each symbol.

| Signals | Meaning |
|---|---|
| `cfg_ready`, `cfg_len_we`, `cfg_len`, `cfg_first_code`, `cfg_first_symbol`, `cfg_count` | Between blocks, write lengths 1 through `MAXLEN`. Each row gives the first right-aligned code, the first zero-based ordinal, and the number of codes of that length. Write zero rows for absent lengths. |
| `cfg_symbol_we`, `cfg_symbol_index`, `cfg_symbol` | Write the symbol for each referenced ordinal. Ordinals follow canonical order by length and symbol. The two write strobes can share an idle cycle. |
| `s_valid`, `s_ready`, `s_data`, `s_bits`, `s_last` | MSB-first words with `W` valid bits until the last word. A partial final word carries its exact bit count. A zero-bit closing word is supported. |
| `m_valid`, `m_ready`, `m_symbol`, `m_has_symbol`, `m_last`, `m_error` | One symbol per transfer. The final decoded symbol carries `m_last`. An empty block emits a symbol-less terminal beat. |

An invalid prefix, truncated code or malformed bit count drains through the input's final word, then emits a symbol-less terminal beat with `m_error` asserted. The receiver discards the failed block. Reload tables only between blocks, when `cfg_ready` is high. Use the encoder table and decoder tables generated from the same set of lengths.

## PPA

<!-- PPA-TABLE:BEGIN -->
| Config | Parameters | LUT | FF | BRAM | DSP | Fmax (MHz) | Dynamic power (mW) |
|---|---|--:|--:|--:|--:|--:|--:|
| `enc_n1_w64` | N=1, W=64 | n/a | n/a | n/a | n/a | n/a | n/a |
| `enc_n2_w64` | N=2, W=64 | n/a | n/a | n/a | n/a | n/a | n/a |
| `enc_n4_w64` | N=4, W=64 | n/a | n/a | n/a | n/a | n/a | n/a |
| `enc_n8_w64` | N=8, W=64 | n/a | n/a | n/a | n/a | n/a | n/a |
| `enc_n8_w128` | N=8, W=128 | n/a | n/a | n/a | n/a | n/a | n/a |
| `enc_n4_max15` | N=4, W=64, MAXLEN=15 | n/a | n/a | n/a | n/a | n/a | n/a |
| `dec_w16` | W=16 | n/a | n/a | n/a | n/a | n/a | n/a |
| `dec_w64` | W=64 | n/a | n/a | n/a | n/a | n/a | n/a |
| `dec_w64_max15` | W=64, MAXLEN=15 | n/a | n/a | n/a | n/a | n/a | n/a |

- **Vivado**: Vivado, part `xczu7ev-ffvc1156-2-e` (ZCU104), out-of-context, placed and routed. Fmax = 1 / (clock period − WNS), capped by the clock pulse-width limit. BRAM counts RAMB36 tiles (a RAMB18 is 0.5).
- **Dynamic power** is Vivado's vectorless estimate at the constrained clock, so compare it between configurations, not against measurements.
- n/a means the run is missing or failed. Raw tool reports are not committed; the parsed CSV files are in [`ppa/results/`](ppa/results/).

**Yosys estimate (pre-route).** No vendor result exists yet for the configurations below. These are synthesis-only cell counts, with no placement, routing, timing or power, so they are estimates and not final PPA.

| Config | Parameters | LUT (est.) | LUT1 / 2 / 3 / 4 / 5 / 6 | FF (est.) | Carry (est.) | BRAM (est.) | DSP (est.) |
|---|---|--:|--:|--:|--:|--:|--:|
| `enc_n1_w64` | N=1, W=64 | 515 (80 as RAM) | 9 / 141 / 116 / 61 / 99 / 9 | 618 | 4 | 0.5 | 0 |
| `enc_n2_w64` | N=2, W=64 | 664 (80 as RAM) | 11 / 146 / 170 / 95 / 148 / 14 | 703 | 5 | 1.0 | 0 |
| `enc_n4_w64` | N=4, W=64 | 1,020 (80 as RAM) | 12 / 191 / 316 / 130 / 249 / 42 | 871 | 7 | 2.0 | 0 |
| `enc_n8_w64` | N=8, W=64 | 2,095 (120 as RAM) | 16 / 298 / 636 / 319 / 570 / 136 | 1,345 | 12 | 4.0 | 0 |
| `enc_n8_w128` | N=8, W=128 | 2,417 (160 as RAM) | 16 / 419 / 761 / 392 / 566 / 103 | 1,671 | 12 | 4.0 | 0 |
| `enc_n4_max15` | N=4, W=64, MAXLEN=15 | 1,133 (80 as RAM) | 12 / 183 / 373 / 146 / 285 / 54 | 928 | 7 | 2.0 | 0 |
| `dec_w16` | W=16 | 732 (64 as RAM) | 75 / 233 / 68 / 52 / 149 / 91 | 396 | 45 | 0.0 | 0 |
| `dec_w64` | W=64 | 1,092 (64 as RAM) | 77 / 239 / 237 / 60 / 287 / 128 | 446 | 45 | 0.0 | 0 |
| `dec_w64_max15` | W=64, MAXLEN=15 | 1,293 (64 as RAM) | 118 / 349 / 224 / 110 / 264 / 164 | 581 | 63 | 0.0 | 0 |

- **Yosys**: Yosys 0.70+370, `synth_xilinx -family xcup`, flattened, no I/O buffers. Carry is in CARRY8 units (Yosys maps CARRY4 cells; two make one unit). BRAM counts RAMB36 tiles (a RAMB18 is 0.5).
- Expect differences from the vendor numbers: Vivado packs two small LUTs into one LUT6, and absorbs pipeline registers into DSP and block RAM primitives, which Yosys does not do for this family.
<!-- PPA-TABLE:END -->

## Run locally

```bash
make lint
make test
make quick
make synth
```

Use Python 3.10 or later, pytest, Icarus Verilog and Verilator. Yosys is needed for synthesis and matplotlib for figures. On Windows, use `make PY=python` with your RTL tool directory ahead of older tool installations.

The software CLI produces a standalone byte payload and a JSON sidecar with each stream’s valid bit count. Use the same canonical table for both operations.

```bash
python -m huffman table input.bin lengths.json --max-bits 12
python scripts/table_hex.py lengths.json encoder_table.hex --decoder-prefix decoder_table
python -m huffman encode input.bin lengths.json packed.bin
python -m huffman decode packed.bin lengths.json recovered.bin
```

The encoder regression compares every output word and bit count against the Python model. The decoder regression covers input gaps, downstream stalls, reload, malformed input and partial or empty final beats. An integrated test connects the hardware encoder directly to the hardware decoder and checks 605 output beats.

The RTL supports a single packed stream at the decoder. The file CLI supports round-robin striped streams in software. `scripts/make_figures.py` regenerates the diagrams.

## Source layout

- `rtl/` contains Verilog-2005 and the stream packer from the standalone [stream bit packer](https://github.com/omar1405/stream-bit-packer).
- `huffman/` contains the reference model and byte-file CLI.
- `tb/` and `tests/` contain RTL scoreboards and software tests.
- `ppa/` contains the implementation and synthesis configurations.

## References

- D. A. Huffman, “A Method for the Construction of Minimum-Redundancy Codes,” 1952.
- L. L. Larmore and D. S. Hirschberg, “A Fast Algorithm for Optimal Length-Limited Huffman Codes,” 1990.
- P. Deutsch, “DEFLATE Compressed Data Format Specification version 1.3,” RFC 1951, §3.2.2. [RFC Editor](https://www.rfc-editor.org/rfc/rfc1951#section-3.2.2)

Released under the [MIT License](LICENSE).
