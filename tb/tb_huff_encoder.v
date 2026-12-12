// SPDX-License-Identifier: MIT
`timescale 1ns / 1ps

module tb_huff_encoder;
    parameter SYM_W = 8;
    parameter MAXLEN = 12;
    parameter N = 4;
    parameter W = 64;

    localparam LEN_W = $clog2(MAXLEN + 1);
    localparam ENTRY_W = MAXLEN + LEN_W;
    localparam SYM_DATA_W = N * SYM_W;
    localparam PAYLOAD_W = (ENTRY_W > SYM_DATA_W) ? ENTRY_W : SYM_DATA_W;
    localparam CMD_W = 4 + N + PAYLOAD_W;
    localparam VBIT_W = $clog2(W) + 1;
    localparam WORD_W = W + VBIT_W + 1;
    localparam MAX_CASE = 8192;
    localparam [1:0] CFG = 2'd0, INPUT = 2'd1, ERROR = 2'd2;

    reg clk = 0;
    reg rst = 1;
    always #5 clk = ~clk;

    reg [ENTRY_W-1:0] cfg_tdata;
    reg cfg_tvalid = 0;
    wire cfg_tready;
    reg [SYM_DATA_W-1:0] s_tdata;
    reg [N-1:0] s_tkeep;
    reg s_tvalid = 0;
    wire s_tready;
    reg s_tlast;
    wire [W-1:0] m_tdata;
    wire m_tvalid;
    reg m_tready = 0;
    wire m_tlast;
    wire [VBIT_W-1:0] m_tvbits;
    reg clear_error = 0;
    wire error;

    huff_encoder #(.SYM_W(SYM_W), .MAXLEN(MAXLEN), .N(N), .W(W)) dut (
        .clk(clk), .rst(rst),
        .cfg_tdata(cfg_tdata), .cfg_tvalid(cfg_tvalid), .cfg_tready(cfg_tready),
        .s_tdata(s_tdata), .s_tkeep(s_tkeep), .s_tvalid(s_tvalid),
        .s_tready(s_tready), .s_tlast(s_tlast),
        .m_tdata(m_tdata), .m_tvalid(m_tvalid), .m_tready(m_tready),
        .m_tlast(m_tlast), .m_tvbits(m_tvbits),
        .clear_error(clear_error), .error(error)
    );

    reg [CMD_W-1:0] commands [0:MAX_CASE-1];
    reg [WORD_W-1:0] expected [0:MAX_CASE-1];
    reg [CMD_W-1:0] cmd;
    reg active = 0;
    reg [1:0] kind;
    reg fullrate;
    reg last;
    reg [N-1:0] keep;
    reg [PAYLOAD_W-1:0] payload;
    reg [31:0] random_state;
    reg [WORD_W-1:0] stalled_word;
    reg was_stalled = 0;
    reg [2047:0] input_path, expected_path;
    integer command_count, word_count, gap_pct, stall_pct;
    integer ci = 0, wi = 0, clocks = 0, complete_clocks = 0, table_writes = 0;
    integer throughput_beats = 0, stalled_inputs = 0;

    initial begin
        if (!$value$plusargs("commands=%s", input_path)
            || !$value$plusargs("expected=%s", expected_path)
            || !$value$plusargs("command_count=%d", command_count)
            || !$value$plusargs("word_count=%d", word_count)
            || !$value$plusargs("seed=%d", random_state)
            || !$value$plusargs("gap=%d", gap_pct)
            || !$value$plusargs("stall=%d", stall_pct)) begin
            $display("FAIL: missing arguments");
            $finish(1);
        end
        $readmemh(input_path, commands, 0, command_count - 1);
        $readmemh(expected_path, expected, 0, word_count - 1);
        repeat (4) @(negedge clk);
        rst <= 0;
    end

    always @(negedge clk) begin
        if (!rst) begin
            random_state = random_state * 32'd1664525 + 32'd1013904223;
            m_tready = (random_state[31:16] % 100) >= stall_pct;
            random_state = random_state * 32'd1664525 + 32'd1013904223;
            if (!active) begin
                cfg_tvalid = 0;
                s_tvalid = 0;
                clear_error = 0;
                if (ci < command_count) begin
                    cmd = commands[ci];
                    {kind, fullrate, last, keep, payload} = cmd;
                    if ((kind != ERROR || wi >= (payload >> 1))
                        && (fullrate || (random_state[31:16] % 100) >= gap_pct)) begin
                        active = 1;
                        case (kind)
                            CFG: begin
                                cfg_tvalid = 1;
                                cfg_tdata = payload[ENTRY_W-1:0];
                            end
                            INPUT: begin
                                s_tvalid = 1;
                                s_tdata = payload[SYM_DATA_W-1:0];
                                s_tkeep = keep;
                                s_tlast = last;
                            end
                            ERROR: clear_error = 1;
                        endcase
                    end
                end
            end
        end
    end

    always @(posedge clk) begin
        if (!rst) begin
            if (dut.u_packer.g_valid && !dut.u_packer.unused_ser_ready) begin
                $display("FAIL: packer output group overflow");
                $finish(1);
            end
            clocks = clocks + 1;
            if (clocks > command_count * 60 + word_count * 60 + 1000) begin
                $display("FAIL: timeout with commands %0d/%0d, words %0d/%0d",
                         ci, command_count, wi, word_count);
                $finish(1);
            end

            if (s_tready && (table_writes == 0 || table_writes % (1 << SYM_W) != 0)) begin
                $display("FAIL: input ready with incomplete table");
                $finish(1);
            end
            if (cfg_tvalid && cfg_tready) begin
                table_writes = table_writes + 1;
                ci = ci + 1;
                active = 0;
            end
            if (s_tvalid) begin
                if (!s_tready) stalled_inputs = stalled_inputs + 1;
                if (fullrate && !s_tready) begin
                    $display("FAIL: loss of full-rate input at command %0d", ci);
                    $finish(1);
                end
                if (s_tready) begin
                    if (fullrate) throughput_beats = throughput_beats + 1;
                    ci = ci + 1;
                    active = 0;
                end
            end
            if (clear_error) begin
                if (error !== payload[0]) begin
                    $display("FAIL: expected sticky error %b, observed %b", payload[0], error);
                    $finish(1);
                end
                ci = ci + 1;
                active = 0;
            end

            if (was_stalled
                && (!m_tvalid || {m_tlast, m_tvbits, m_tdata} !== stalled_word)) begin
                $display("FAIL: unstable output under backpressure");
                $finish(1);
            end
            was_stalled = m_tvalid && !m_tready;
            stalled_word = {m_tlast, m_tvbits, m_tdata};
            if (m_tvalid && m_tready) begin
                if (wi >= word_count || stalled_word !== expected[wi]) begin
                    $display("FAIL: output %0d got %h expected %h", wi, stalled_word, expected[wi]);
                    $finish(1);
                end
                wi = wi + 1;
            end
            if (ci == command_count && wi == word_count) begin
                complete_clocks = complete_clocks + 1;
                if (complete_clocks == 20) begin
                    if (error !== 1'b0) begin
                        $display("FAIL: unexpected sticky error at completion");
                        $finish(1);
                    end
                    $display("PASS: %0d output words, %0d full-rate beats, %0d input stall cycles",
                             wi, throughput_beats, stalled_inputs);
                    $finish;
                end
            end
        end
    end
endmodule
