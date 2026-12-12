// SPDX-License-Identifier: MIT
// Vector-driven bench of huff_decoder_multi.
//
// The run is a list of segments. Each segment loads a table, then feeds every
// stream its words, each stream at its own pace, and ends when the expected
// number of output beats has arrived.
//
// Files (hex, one entry per line, fields from the most significant bit)
//   +cfg=       {segment[7:0], kind, payload}; kind 0 is a length row
//               {length, first code, first ordinal, count}, kind 1 a symbol
//               {ordinal, symbol}
//   +words=     {segment[7:0], stream[7:0], last, bits, data}
//   +expected=  {any, consecutive, error, last, keep, symbols}. `any` stands for
//               all beats of one block up to its last beat, which must carry
//               m_error. `consecutive` requires the beat in the clock after the
//               one before it.
//   +segments=  number of expected entries at the end of each segment
// Counts: +cfg_count= +word_count= +output_count= +segment_count=
// Pace:   +seed= +gap= (percent of idle clocks per stream) +stall= (percent for m_ready)
`timescale 1ns / 1ps

module tb_huff_decoder_multi;
    parameter SYM_W = 8;
    parameter MAXLEN = 12;
    parameter W = 64;
    parameter STREAMS = 4;

    localparam LEN_W = $clog2(MAXLEN + 1);
    localparam VBIT_W = $clog2(W + 1);
    localparam LEN_CMD_W = LEN_W + MAXLEN + 2 * SYM_W + 1;
    localparam CFG_W = 8 + 1 + LEN_CMD_W;
    localparam WORD_W = 8 + 8 + 1 + VBIT_W + W;
    localparam BEAT_W = 2 + STREAMS + STREAMS * SYM_W;
    localparam EXP_W = 2 + BEAT_W;
    localparam MAX_CASE = 65536;

    reg clk = 0;
    reg rst = 1;
    always #5 clk = ~clk;

    wire cfg_ready;
    reg cfg_len_we = 0;
    reg [LEN_W-1:0] cfg_len = 0;
    reg [MAXLEN-1:0] cfg_first_code = 0;
    reg [SYM_W-1:0] cfg_first_symbol = 0;
    reg [SYM_W:0] cfg_count = 0;
    reg cfg_symbol_we = 0;
    reg [SYM_W-1:0] cfg_symbol_index = 0;
    reg [SYM_W-1:0] cfg_symbol = 0;
    reg [STREAMS-1:0] s_valid = 0;
    wire [STREAMS-1:0] s_ready;
    reg [STREAMS*W-1:0] s_data = 0;
    reg [STREAMS*VBIT_W-1:0] s_bits = 0;
    reg [STREAMS-1:0] s_last = 0;
    wire m_valid;
    reg m_ready = 0;
    wire [STREAMS*SYM_W-1:0] m_symbols;
    wire [STREAMS-1:0] m_keep;
    wire m_last;
    wire m_error;

    huff_decoder_multi #(.SYM_W(SYM_W), .MAXLEN(MAXLEN), .W(W), .STREAMS(STREAMS)) dut (
        .clk(clk), .rst(rst),
        .cfg_ready(cfg_ready), .cfg_len_we(cfg_len_we), .cfg_len(cfg_len),
        .cfg_first_code(cfg_first_code), .cfg_first_symbol(cfg_first_symbol),
        .cfg_count(cfg_count), .cfg_symbol_we(cfg_symbol_we),
        .cfg_symbol_index(cfg_symbol_index), .cfg_symbol(cfg_symbol),
        .s_valid(s_valid), .s_ready(s_ready), .s_data(s_data), .s_bits(s_bits), .s_last(s_last),
        .m_valid(m_valid), .m_ready(m_ready), .m_symbols(m_symbols), .m_keep(m_keep),
        .m_last(m_last), .m_error(m_error)
    );

    reg [CFG_W-1:0] cfg_mem [0:MAX_CASE-1];
    reg [WORD_W-1:0] word_mem [0:MAX_CASE-1];
    reg [EXP_W-1:0] exp_mem [0:MAX_CASE-1];
    reg [31:0] seg_end [0:255];
    reg [2047:0] cfg_path, words_path, expected_path, segments_path;
    integer cfg_count_arg, word_count, output_count, segment_count, gap_pct, stall_pct;
    reg [31:0] random_state;
    integer segment = 0, ci = 0, oi = 0, clocks = 0, done_clocks = 0;
    integer beats = 0, symbols = 0, consecutive = 0, lane;
    reg cfg_driving = 0;
    reg feeding = 0;
    reg fired_last_clock = 0;
    reg [STREAMS-1:0] fired = 0;
    reg was_stalled = 0;
    reg [BEAT_W-1:0] stalled_beat;
    reg [EXP_W-1:0] want;
    reg bad;
    wire [BEAT_W-1:0] beat = {m_error, m_last, m_keep, m_symbols};

    initial begin
        if (!$value$plusargs("cfg=%s", cfg_path) || !$value$plusargs("words=%s", words_path)
            || !$value$plusargs("expected=%s", expected_path) || !$value$plusargs("segments=%s", segments_path)
            || !$value$plusargs("cfg_count=%d", cfg_count_arg) || !$value$plusargs("word_count=%d", word_count)
            || !$value$plusargs("output_count=%d", output_count)
            || !$value$plusargs("segment_count=%d", segment_count)
            || !$value$plusargs("seed=%d", random_state)
            || !$value$plusargs("gap=%d", gap_pct) || !$value$plusargs("stall=%d", stall_pct)) begin
            $display("FAIL: missing arguments");
            $finish(1);
        end
        $readmemh(cfg_path, cfg_mem, 0, cfg_count_arg - 1);
        $readmemh(words_path, word_mem, 0, word_count - 1);
        $readmemh(expected_path, exp_mem, 0, output_count - 1);
        $readmemh(segments_path, seg_end, 0, segment_count - 1);
        repeat (4) @(negedge clk);
        rst <= 0;
    end

    // Table of the current segment, then release the streams.
    always @(negedge clk) begin
        if (!rst) begin
            random_state = random_state * 32'd1664525 + 32'd1013904223;
            m_ready = (random_state[31:16] % 100) >= stall_pct;
            if (!cfg_driving) begin
                cfg_len_we = 0;
                cfg_symbol_we = 0;
                if (!feeding && segment < segment_count) begin
                    if (ci < cfg_count_arg && cfg_mem[ci][CFG_W-1 -: 8] == segment[7:0]) begin
                        cfg_driving = 1;
                        if (cfg_mem[ci][LEN_CMD_W]) begin
                            cfg_symbol_we = 1;
                            {cfg_symbol_index, cfg_symbol} = cfg_mem[ci][2*SYM_W-1:0];
                        end else begin
                            cfg_len_we = 1;
                            {cfg_len, cfg_first_code, cfg_first_symbol, cfg_count} = cfg_mem[ci][LEN_CMD_W-1:0];
                        end
                    end else begin
                        feeding = 1;
                    end
                end
            end
        end
    end

    // One driver per stream, each with its own pace.
    genvar g;
    generate
        for (g = 0; g < STREAMS; g = g + 1) begin : g_driver
            integer next_word;
            reg [31:0] pace;
            reg active;
            initial begin
                next_word = 0;
                active = 0;
                pace = 32'd77 + g * 32'd7919;
            end
            always @(negedge clk) begin
                if (!rst) begin
                    if (active && fired[g]) active = 0;
                    if (!active) begin
                        s_valid[g] = 1'b0;
                        while (next_word < word_count && word_mem[next_word][WORD_W-9 -: 8] != g)
                            next_word = next_word + 1;
                        pace = pace * 32'd1664525 + 32'd1013904223 + random_state;
                        if (feeding && next_word < word_count
                            && word_mem[next_word][WORD_W-1 -: 8] == segment[7:0]
                            && (pace[31:16] % 100) >= gap_pct) begin
                            s_valid[g] = 1'b1;
                            s_last[g] = word_mem[next_word][W + VBIT_W];
                            s_bits[g*VBIT_W +: VBIT_W] = word_mem[next_word][W +: VBIT_W];
                            s_data[g*W +: W] = word_mem[next_word][W-1:0];
                            next_word = next_word + 1;
                            active = 1;
                        end
                    end
                end
            end
        end
    endgenerate

    always @(posedge clk) begin
        fired <= s_valid & s_ready;
        if (!rst) begin
            clocks = clocks + 1;
            if (clocks > 60 * (cfg_count_arg + word_count + output_count) + 5000) begin
                $display("FAIL: timeout in segment %0d, table entry %0d/%0d, output %0d/%0d",
                         segment, ci, cfg_count_arg, oi, output_count);
                $finish(1);
            end
            if ((cfg_len_we || cfg_symbol_we) && cfg_ready) begin
                ci = ci + 1;
                cfg_driving = 0;
            end

            if (was_stalled && (!m_valid || beat !== stalled_beat)) begin
                $display("FAIL: unstable stalled output");
                $finish(1);
            end
            was_stalled = m_valid && !m_ready;
            stalled_beat = beat;

            if (m_valid && m_ready) begin
                if (oi >= output_count) begin
                    $display("FAIL: beat after the last expected one");
                    $finish(1);
                end
                want = exp_mem[oi];
                beats = beats + 1;
                if (want[EXP_W-1]) begin
                    // a failed block: any beats, then a last beat with the error flag
                    if (m_last) begin
                        if (!m_error) begin
                            $display("FAIL: output %0d, a failed block ended without m_error", oi);
                            $finish(1);
                        end
                        oi = oi + 1;
                    end
                end else begin
                    bad = (beat[BEAT_W-1 -: 2 + STREAMS] !== want[BEAT_W-1 -: 2 + STREAMS]);
                    for (lane = 0; lane < STREAMS; lane = lane + 1)
                        if (m_keep[lane] && m_symbols[lane*SYM_W +: SYM_W] !== want[lane*SYM_W +: SYM_W])
                            bad = 1;
                    if (bad) begin
                        $display("FAIL: output %0d got %h, expected %h", oi, beat, want[BEAT_W-1:0]);
                        $finish(1);
                    end
                    if (want[EXP_W-2]) begin
                        if (!fired_last_clock) begin
                            $display("FAIL: rate test, output %0d did not follow the one before it", oi);
                            $finish(1);
                        end
                        consecutive = consecutive + 1;
                    end
                    for (lane = 0; lane < STREAMS; lane = lane + 1)
                        if (m_keep[lane]) symbols = symbols + 1;
                    oi = oi + 1;
                end
            end
            fired_last_clock = m_valid && m_ready;

            if (feeding && segment < segment_count && oi == seg_end[segment]) begin
                feeding = 0;
                segment = segment + 1;
            end
            if (segment == segment_count) begin
                done_clocks = done_clocks + 1;
                if (m_valid && done_clocks > 1) begin
                    $display("FAIL: output after the last segment");
                    $finish(1);
                end
                if (done_clocks == 20) begin
                    $display("PASS: %0d beats, %0d symbols, %0d consecutive beats, %0d clocks",
                             beats, symbols, consecutive, clocks);
                    $finish;
                end
            end
        end
    end
endmodule
