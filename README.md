# Canonical Huffman FPGA codec

[![CI](https://github.com/omar1405/canonical-huffman-fpga/actions/workflows/ci.yml/badge.svg)](https://github.com/omar1405/canonical-huffman-fpga/actions/workflows/ci.yml)
![Verilog-2005](https://img.shields.io/badge/Verilog-2005-257de0)
![MIT](https://img.shields.io/badge/license-MIT-green)

A parameterized canonical Huffman codec with a parallel encoder, a single-stream decoder, a multi-stream decoder that returns several symbols per clock, and a bit-exact Python reference. The software builds optimal length-limited tables with package-merge and supports byte-file round trips and independent round-robin streams.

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

## Multi-stream decoder

A Huffman decoder cannot start a code before it knows where the preceding code ends, so one bitstream gives at most one symbol per clock. `huff_decoder_multi` removes that limit with the encoder's help: the encoder deals the symbols round-robin over `STREAMS` independent bitstreams (`encode_striped` in the Python model, or one `huff_encoder` per stream), and the decoder runs one `huff_decoder` per stream and puts the symbols back in order.

| Signals | Meaning |
|---|---|
| `cfg_*` | The same table port as `huff_decoder`. One write loads every stream. `cfg_ready` is high when no stream has a block open. |
| `s_valid`, `s_ready`, `s_data`, `s_bits`, `s_last` | One input port per stream, packed side by side: stream `i` uses bit `i` of the one-bit signals, `s_data[i*W +: W]` and `s_bits[i*$clog2(W+1) +: $clog2(W+1)]`. Each stream has its own handshake. |
| `m_valid`, `m_ready`, `m_symbols`, `m_keep`, `m_last`, `m_error` | One beat carries up to `STREAMS` symbols. Lane 0 comes first. `m_keep` marks the lanes that hold a symbol, and the other lanes are zero. Every beat but the last has all lanes kept. An empty block gives one beat with `m_keep = 0` and `m_last`. |

Symbol `k` of a block belongs to stream `k mod STREAMS`, so stream `i` holds one symbol more than stream `i+1` or the same number. `m_error` rises on the beat where a stream reports a decoding error or the streams break that rule, and stays high up to the beat with `m_last`. Discard a block whose last beat has `m_error`. The block after it decodes normally.

A stream can deliver the words of the next block while other streams finish the current one. Load a new table only when `cfg_ready` is high and before any stream receives a word of the block that uses it.

With enough input on every stream and a sink that is always ready, the decoder returns `STREAMS` symbols per clock. The regression checks this for 364 consecutive beats with 4, 5 and 8 streams. The streams share only the output handshake.

## PPA

<!-- PPA-TABLE:BEGIN -->
| Config | Parameters | LUT | FF | BRAM | DSP | Fmax (MHz) | Dynamic power (mW) |
|---|---|--:|--:|--:|--:|--:|--:|
| `enc_n1_w64` | N=1, W=64 | 312 (52 as RAM) | 514 | 0.5 | 0 | 579 | 15 |
| `enc_n2_w64` | N=2, W=64 | 445 (56 as RAM) | 623 | 1.0 | 0 | 498 | 19 |
| `enc_n4_w64` | N=4, W=64 | 762 (72 as RAM) | 841 | 2.0 | 0 | 485 | 28 |
| `enc_n8_w64` | N=8, W=64 | 1,511 (100 as RAM) | 1,284 | 4.0 | 0 | 408 | 45 |
| `enc_n8_w128` | N=8, W=128 | 1,711 (136 as RAM) | 1,610 | 4.0 | 0 | 409 | 53 |
| `enc_n4_max15` | N=4, W=64, MAXLEN=15 | 860 (80 as RAM) | 922 | 2.0 | 0 | 487 | 32 |
| `dec_w16` | W=16 | 693 (40 as RAM) | 396 | 0.0 | 0 | 270 | 13 |
| `dec_w64` | W=64 | 978 (40 as RAM) | 446 | 0.0 | 0 | 263 | 15 |
| `dec_w64_max15` | W=64, MAXLEN=15 | 1,158 (40 as RAM) | 582 | 0.0 | 0 | 229 | 24 |
| `dec_multi_n4_w64` | STREAMS=4, W=64 | n/a | n/a | n/a | n/a | n/a | n/a |
| `dec_multi_n8_w64` | STREAMS=8, W=64 | n/a | n/a | n/a | n/a | n/a | n/a |

- **Vivado**: Vivado 2025.2, part `xczu7ev-ffvc1156-2-e` (ZCU104), out-of-context, placed and routed. Fmax is the lowest of three limits: the worst logic path, 1 / (clock period − WNS); the minimum clock period of the cells used, from the pulse-width checks of the timing report (637 MHz for a RAMB36); and the 775 MHz limit of the clock buffer (DS925, speed grade -2), which an out-of-context run does not contain. BRAM counts RAMB36 tiles (a RAMB18 is 0.5).
- **Dynamic power** is Vivado's vectorless estimate at the constrained clock.
- n/a means the run is missing or failed. Parsed CSV files are in [`ppa/results/`](ppa/results/).

**Yosys estimates.** The table reports mapped resources before place and route. Physical timing and power require a vendor implementation run.

| Config | Parameters | LUT (est.) | LUT1 / 2 / 3 / 4 / 5 / 6 | FF (est.) | Carry (est.) | BRAM (est.) | DSP (est.) |
|---|---|--:|--:|--:|--:|--:|--:|
| `dec_multi_n4_w64` | STREAMS=4, W=64 | 4,337 (256 as RAM) | 308 / 1,050 / 903 / 221 / 1,057 / 542 | 1,789 | 180 | 0.0 | 0 |
| `dec_multi_n8_w64` | STREAMS=8, W=64 | 8,600 (512 as RAM) | 616 / 2,067 / 1,790 / 455 / 2,030 / 1,130 | 3,577 | 360 | 0.0 | 0 |

- **Yosys**: Yosys 0.70+370, `synth_xilinx -family xcup`, flattened, no I/O buffers. Carry is in CARRY8 units (Yosys maps CARRY4 cells; two make one unit). BRAM counts RAMB36 tiles (a RAMB18 is 0.5).
- This mapping counts the individual Yosys logic and storage primitives.
<!-- PPA-TABLE:END -->

All runs used a 2.5 ns clock constraint (400 MHz). The six encoder configurations meet it, from 579 MHz with one lane to 408 MHz with eight. The three decoder configurations do not: they close at 229 to 270 MHz, so constrain the decoder at 4 ns (W=16 or W=64 with 12-bit codes) or 4.5 ns (15-bit codes). The figures are from place and route only; nothing here has run on a board.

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

The multi-stream regression decodes striped blocks of the Python model with 1 to 8 streams, each stream at its own pace, and checks blocks whose streams hold inconsistent symbol counts or a cut code. The file CLI writes the same round-robin striped streams in software. `scripts/make_figures.py` regenerates the diagrams.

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
