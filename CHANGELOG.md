# Changelog

## 1.1.0 (2026-12-12)

- Add `huff_decoder_multi`, which decodes round-robin striped streams side by side and returns one symbol per stream per clock.
- Add Vivado place-and-route results for the encoder and decoder.

## 1.0.0 (2026-12-12)

- Add a parameterized multi-lane canonical Huffman encoder and streaming bit packer.
- Add a single-stream canonical decoder with block-level error reporting.
- Add the length-limited Python reference, file CLI and RTL scoreboards.
- Add FPGA synthesis configurations and reproducible resource reports.
