// SPDX-License-Identifier: MIT
`timescale 1ns / 1ps

module tb_huff_decoder;
    parameter SYM_W = 8;
    parameter MAXLEN = 12;
    parameter W = 64;

    localparam LEN_W = $clog2(MAXLEN + 1);
    localparam VBIT_W = $clog2(W + 1);
    localparam LEN_CMD_W = LEN_W + MAXLEN + 2 * SYM_W + 1;
    localparam INPUT_CMD_W = W + VBIT_W + 1;
    localparam PAYLOAD_W = (LEN_CMD_W > INPUT_CMD_W) ? LEN_CMD_W : INPUT_CMD_W;
    localparam CMD_W = PAYLOAD_W + 2;
    localparam OUT_W = SYM_W + 3;
    localparam MAX_CASE = 16384;
    localparam [1:0] CFG_LEN = 2'd0, CFG_SYMBOL = 2'd1, INPUT_WORD = 2'd2;

    reg clk = 0;
    reg rst = 1;
    always #5 clk = ~clk;

    wire cfg_ready;
    reg cfg_len_we = 0;
    reg [LEN_W-1:0] cfg_len;
    reg [MAXLEN-1:0] cfg_first_code;
    reg [SYM_W-1:0] cfg_first_symbol;
    reg [SYM_W:0] cfg_count;
    reg cfg_symbol_we = 0;
    reg [SYM_W-1:0] cfg_symbol_index;
    reg [SYM_W-1:0] cfg_symbol;
    reg s_valid = 0;
    wire s_ready;
    reg [W-1:0] s_data;
    reg [VBIT_W-1:0] s_bits;
    reg s_last;
    wire m_valid;
    reg m_ready = 0;
    wire [SYM_W-1:0] m_symbol;
    wire m_has_symbol;
    wire m_last;
    wire m_error;

    huff_decoder #(.SYM_W(SYM_W), .MAXLEN(MAXLEN), .W(W)) dut (
        .clk(clk), .rst(rst),
        .cfg_ready(cfg_ready), .cfg_len_we(cfg_len_we), .cfg_len(cfg_len),
        .cfg_first_code(cfg_first_code), .cfg_first_symbol(cfg_first_symbol),
        .cfg_count(cfg_count), .cfg_symbol_we(cfg_symbol_we),
        .cfg_symbol_index(cfg_symbol_index), .cfg_symbol(cfg_symbol),
        .s_valid(s_valid), .s_ready(s_ready), .s_data(s_data), .s_bits(s_bits), .s_last(s_last),
        .m_valid(m_valid), .m_ready(m_ready), .m_symbol(m_symbol),
        .m_has_symbol(m_has_symbol), .m_last(m_last), .m_error(m_error)
    );

    reg [CMD_W-1:0] commands [0:MAX_CASE-1];
    reg [OUT_W:0] expected [0:MAX_CASE-1];
    reg [1:0] kind;
    reg [PAYLOAD_W-1:0] payload;
    wire [OUT_W-1:0] output_data;
    reg [OUT_W-1:0] stalled_output;
    reg [31:0] random_state;
    reg [2047:0] commands_path, expected_path;
    reg driving = 0;
    reg was_stalled = 0;
    reg packet_open = 0;
    integer command_count, output_count, gap_pct, stall_pct;
    integer ci = 0, oi = 0, clocks = 0, done_clocks = 0;
    integer consecutive = 0, input_stalls = 0, output_stalls = 0, reload_waits = 0;

    assign output_data = {m_last, m_has_symbol, m_error, m_symbol};

    initial begin
        if (!$value$plusargs("commands=%s", commands_path)
            || !$value$plusargs("expected=%s", expected_path)
            || !$value$plusargs("command_count=%d", command_count)
            || !$value$plusargs("output_count=%d", output_count)
            || !$value$plusargs("seed=%d", random_state)
            || !$value$plusargs("gap=%d", gap_pct)
            || !$value$plusargs("stall=%d", stall_pct)) begin
            $display("FAIL: missing arguments");
            $finish(1);
        end
        $readmemh(commands_path, commands, 0, command_count - 1);
        $readmemh(expected_path, expected, 0, output_count - 1);
        repeat (4) @(negedge clk);
        rst <= 0;
    end

    always @(negedge clk) begin
        if (!rst) begin
            random_state = random_state * 32'd1664525 + 32'd1013904223;
            m_ready = (random_state[31:16] % 100) >= stall_pct;
            random_state = random_state * 32'd1664525 + 32'd1013904223;
            if (!driving) begin
                cfg_len_we = 0;
                cfg_symbol_we = 0;
                s_valid = 0;
                if (ci < command_count && (random_state[31:16] % 100) >= gap_pct) begin
                    {kind, payload} = commands[ci];
                    driving = 1;
                    case (kind)
                        CFG_LEN: begin
                            cfg_len_we = 1;
                            {cfg_len, cfg_first_code, cfg_first_symbol, cfg_count} = payload[LEN_CMD_W-1:0];
                        end
                        CFG_SYMBOL: begin
                            cfg_symbol_we = 1;
                            {cfg_symbol_index, cfg_symbol} = payload[2*SYM_W-1:0];
                        end
                        INPUT_WORD: begin
                            s_valid = 1;
                            {s_last, s_bits, s_data} = payload[INPUT_CMD_W-1:0];
                        end
                        default: begin
                            $display("FAIL: invalid test command");
                            $finish(1);
                        end
                    endcase
                end
            end
        end
    end

    always @(posedge clk) begin
        if (!rst) begin
            clocks = clocks + 1;
            if (clocks > 80 * (command_count + output_count) + 1000) begin
                $display("FAIL: timeout at command %0d/%0d, output %0d/%0d", ci, command_count, oi, output_count);
                $finish(1);
            end
            if (packet_open && cfg_ready) begin
                $display("FAIL: configuration ready during a block");
                $finish(1);
            end
            if ((cfg_len_we || cfg_symbol_we) && !cfg_ready) reload_waits = reload_waits + 1;
            if (s_valid && !s_ready) input_stalls = input_stalls + 1;
            if (((cfg_len_we || cfg_symbol_we) && cfg_ready) || (s_valid && s_ready)) begin
                ci = ci + 1;
                driving = 0;
            end
            if (s_valid && s_ready) packet_open = 1;

            if (was_stalled && (!m_valid || output_data !== stalled_output)) begin
                $display("FAIL: unstable stalled output");
                $finish(1);
            end
            was_stalled = m_valid && !m_ready;
            stalled_output = output_data;
            if (was_stalled) output_stalls = output_stalls + 1;
            if (oi < output_count && expected[oi][OUT_W] && !(m_valid && m_ready)) begin
                $display("FAIL: rate test stalled before output %0d", oi);
                $finish(1);
            end
            if (m_valid && m_ready) begin
                if (oi >= output_count || output_data !== expected[oi][OUT_W-1:0]) begin
                    $display("FAIL: output %0d got %h, expected %h", oi, output_data, expected[oi][OUT_W-1:0]);
                    $finish(1);
                end
                if (expected[oi][OUT_W]) consecutive = consecutive + 1;
                if (m_last) packet_open = 0;
                oi = oi + 1;
            end
            if (ci == command_count && oi == output_count) begin
                done_clocks = done_clocks + 1;
                if (done_clocks == 20) begin
                    $display("PASS: %0d outputs, %0d consecutive transfers, %0d input stalls, %0d output stalls, %0d reload waits",
                             oi, consecutive, input_stalls, output_stalls, reload_waits);
                    $finish;
                end
            end
        end
    end
endmodule
