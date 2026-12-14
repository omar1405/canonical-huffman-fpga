# Changelog

## 1.1.1 (2026-12-13)

- Speed up the decoder: the code limit and the table offset of each length are computed while the table loads. The single-stream decoders now run at 281 to 332 MHz (229 to 270 MHz before) and the multi-stream decoders at 269 to 272 MHz. The interface and the latency are unchanged.

## 1.1.0 (2026-12-12)

- Add `huff_decoder_multi`, which decodes round-robin striped streams side by side and returns one symbol per stream per clock.
- Add Vivado place-and-route results for the encoder and decoder.

## 1.0.0 (2026-12-12)

- Add a parameterized multi-lane canonical Huffman encoder and streaming bit packer.
- Add a single-stream canonical decoder with block-level error reporting.
- Add the length-limited Python reference, file CLI and RTL scoreboards.
- Add FPGA synthesis configurations and reproducible resource reports.
