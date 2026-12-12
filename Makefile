PY ?= python3
IVERILOG ?= iverilog
VVP ?= vvp
YOSYS ?= yosys
RTL := $(shell cat ppa/files.txt)
LINT := verilator --lint-only -Wall --top-module huff_encoder $(RTL)

.PHONY: all lint test quick roundtrip synth report figures
all: lint test

lint:
	$(LINT)
	$(LINT) -GN=1 -GSYM_W=5 -GMAXLEN=8 -GW=16
	$(LINT) -GN=8 -GMAXLEN=15 -GW=128
	verilator --lint-only -Wall --top-module huff_decoder rtl/huff_decoder.v
	verilator --lint-only -Wall --top-module huff_decoder -GSYM_W=3 -GMAXLEN=8 -GW=7 rtl/huff_decoder.v
	verilator --lint-only -Wall --top-module huff_decoder_multi rtl/huff_decoder.v rtl/huff_decoder_multi.v
	verilator --lint-only -Wall --top-module huff_decoder_multi -GSTREAMS=1 rtl/huff_decoder.v rtl/huff_decoder_multi.v
	verilator --lint-only -Wall --top-module huff_decoder_multi -GSYM_W=3 -GMAXLEN=8 -GW=7 -GSTREAMS=3 rtl/huff_decoder.v rtl/huff_decoder_multi.v

test: roundtrip
	$(PY) -m pytest -q tests
	$(PY) scripts/run_tests.py
	$(PY) scripts/run_decoder_tests.py
	$(PY) scripts/run_multi_decoder_tests.py

quick: roundtrip
	$(PY) -m pytest -q tests
	$(PY) scripts/run_tests.py --quick
	$(PY) scripts/run_decoder_tests.py --quick
	$(PY) scripts/run_multi_decoder_tests.py --quick

roundtrip:
	mkdir -p build/roundtrip
	$(IVERILOG) -g2005 -s tb_huff_roundtrip -o build/roundtrip/codec.vvp $(RTL) tb/tb_huff_roundtrip.v
	$(VVP) -N build/roundtrip/codec.vvp

synth:
	$(PY) ppa/yosys/run_yosys.py --yosys "$(YOSYS)" --runs build/yosys

figures:
	$(PY) scripts/make_figures.py

report:
	$(PY) scripts/ppa_report.py
