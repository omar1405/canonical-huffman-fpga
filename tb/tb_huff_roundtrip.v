// SPDX-License-Identifier: MIT
`timescale 1ns / 1ps

module tb_huff_roundtrip;
    localparam SYM_W = 3, N = 4, W = 16, MAXLEN = 8;
    localparam LEN_W = $clog2(MAXLEN + 1);
    localparam WORD_BITS_W = $clog2(W) + 1;

    reg clk = 0;
    reg rst = 1;
    always #5 clk = ~clk;

    reg [MAXLEN+LEN_W-1:0] enc_cfg_data = 0;
    reg enc_cfg_valid = 0;
    wire enc_cfg_ready;
    reg [N*SYM_W-1:0] input_data = 0;
    reg [N-1:0] input_keep = 0;
    reg input_valid = 0;
    reg input_last = 0;
    wire input_ready;
    wire enc_error;

    wire [W-1:0] payload;
    wire [WORD_BITS_W-1:0] payload_bits;
    wire payload_valid, payload_ready, payload_last;

    huff_encoder #(.SYM_W(SYM_W), .MAXLEN(MAXLEN), .N(N), .W(W)) encoder (
        .clk(clk), .rst(rst),
        .cfg_tdata(enc_cfg_data), .cfg_tvalid(enc_cfg_valid), .cfg_tready(enc_cfg_ready),
        .s_tdata(input_data), .s_tkeep(input_keep), .s_tvalid(input_valid),
        .s_tready(input_ready), .s_tlast(input_last),
        .m_tdata(payload), .m_tvalid(payload_valid), .m_tready(payload_ready),
        .m_tlast(payload_last), .m_tvbits(payload_bits),
        .clear_error(1'b0), .error(enc_error)
    );

    wire dec_cfg_ready;
    reg dec_len_we = 0, dec_sym_we = 0;
    reg [LEN_W-1:0] dec_len = 0;
    reg [MAXLEN-1:0] dec_code = 0;
    reg [SYM_W-1:0] dec_first = 0, dec_index = 0, dec_symbol = 0;
    reg [SYM_W:0] dec_count = 0;

    wire [SYM_W-1:0] result;
    wire result_valid, result_last, result_has_symbol, result_error;
    reg result_ready = 0;

    huff_decoder #(.SYM_W(SYM_W), .MAXLEN(MAXLEN), .W(W)) decoder (
        .clk(clk), .rst(rst), .cfg_ready(dec_cfg_ready),
        .cfg_len_we(dec_len_we), .cfg_len(dec_len), .cfg_first_code(dec_code),
        .cfg_first_symbol(dec_first), .cfg_count(dec_count),
        .cfg_symbol_we(dec_sym_we), .cfg_symbol_index(dec_index), .cfg_symbol(dec_symbol),
        .s_valid(payload_valid), .s_ready(payload_ready), .s_data(payload),
        .s_bits(payload_bits), .s_last(payload_last),
        .m_valid(result_valid), .m_ready(result_ready), .m_symbol(result),
        .m_has_symbol(result_has_symbol), .m_last(result_last), .m_error(result_error)
    );

    reg [SYM_W+1:0] expected [0:2047];
    wire [SYM_W+1:0] received =
        {result_last, result_has_symbol, result_has_symbol ? result : {SYM_W{1'b0}}};
    integer wr = 0, rd = 0, clocks = 0, i, lane;
    reg [N*SYM_W-1:0] symbols;
    reg [N-1:0] mask;
    reg [SYM_W-1:0] symbol;

    task expect_output;
        input has_symbol;
        input last;
        input [SYM_W-1:0] data;
        begin
            expected[wr] = {last, has_symbol, data};
            wr = wr + 1;
        end
    endtask

    task send;
        input [N*SYM_W-1:0] data;
        input [N-1:0] keep;
        input last;
        begin
            @(negedge clk);
            input_data = data;
            input_keep = keep;
            input_last = last;
            input_valid = 1;
            @(posedge clk);
            while (!input_ready) @(posedge clk);
            @(negedge clk);
            input_valid = 0;
        end
    endtask

    task load_tables;
        integer index;
        begin
            // Canonical codes: 0, 100, 101, 110, 1110, 1111.
            for (index = 0; index < 8; index = index + 1) begin
                @(negedge clk);
                enc_cfg_valid = 1;
                case (index)
                    0: enc_cfg_data = {4'd1, 8'b0};
                    1: enc_cfg_data = {4'd3, 8'b100};
                    2: enc_cfg_data = {4'd3, 8'b101};
                    3: enc_cfg_data = {4'd3, 8'b110};
                    4: enc_cfg_data = {4'd4, 8'b1110};
                    5: enc_cfg_data = {4'd4, 8'b1111};
                    default: enc_cfg_data = 0;
                endcase
                @(posedge clk);
                while (!enc_cfg_ready) @(posedge clk);
            end
            @(negedge clk);
            enc_cfg_valid = 0;

            for (index = 1; index <= MAXLEN; index = index + 1) begin
                @(negedge clk);
                dec_len_we = 1;
                dec_len = index[LEN_W-1:0];
                case (index)
                    1: begin dec_code = 0; dec_first = 0; dec_count = 1; end
                    3: begin dec_code = 4; dec_first = 1; dec_count = 3; end
                    4: begin dec_code = 14; dec_first = 4; dec_count = 2; end
                    default: begin dec_code = 0; dec_first = 0; dec_count = 0; end
                endcase
                @(posedge clk);
                while (!dec_cfg_ready) @(posedge clk);
            end
            @(negedge clk);
            dec_len_we = 0;

            for (index = 0; index < 6; index = index + 1) begin
                @(negedge clk);
                dec_sym_we = 1;
                dec_index = index[SYM_W-1:0];
                dec_symbol = index[SYM_W-1:0];
                @(posedge clk);
                while (!dec_cfg_ready) @(posedge clk);
            end
            @(negedge clk);
            dec_sym_we = 0;
        end
    endtask

    initial begin
        repeat (4) @(negedge clk);
        rst <= 0;
        load_tables;

        // Exactly one full word, followed by a zero-bit last marker.
        expect_output(1, 0, 4);
        expect_output(1, 0, 5);
        expect_output(1, 0, 4);
        expect_output(1, 1, 5);
        send({3'd5, 3'd4, 3'd5, 3'd4}, 4'b1111, 0);
        send(0, 0, 1);

        expect_output(0, 1, 0);
        send(0, 0, 1);

        // Run enough sparse and dense beats to propagate sink stalls.
        for (i = 0; i < 180; i = i + 1) begin
            mask = (i % 3 == 0) ? 4'b1010 : 4'b1111;
            for (lane = 0; lane < N; lane = lane + 1) begin
                symbol = (i + 5 * lane) % 6;
                symbols[lane*SYM_W +: SYM_W] = symbol;
                if (mask[lane]) expect_output(1, i == 179 && lane == N-1, symbol);
            end
            send(symbols, mask, i == 179);
        end
        wait (rd == wr);
        repeat (15) @(negedge clk);
        $display("PASS: %0d exact round-trip output beats", rd);
        $finish;
    end

    always @(negedge clk) begin
        if (!rst) result_ready = clocks % 23 >= 8;
    end

    always @(posedge clk) begin
        if (!rst) begin
            clocks = clocks + 1;
            if (clocks > 18000 || enc_error || (result_valid && result_error)) begin
                $display("FAIL: round-trip timeout or protocol error");
                $stop;
            end
            if (result_valid && result_ready) begin
                if (rd >= wr || received !== expected[rd]) begin
                    $display("FAIL: output %0d got %h expected %h", rd, received, expected[rd]);
                    $stop;
                end
                rd = rd + 1;
            end
        end
    end
endmodule
