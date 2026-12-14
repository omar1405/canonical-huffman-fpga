// SPDX-License-Identifier: MIT
`timescale 1ns / 1ps
`default_nettype none

module huff_decoder #(
    parameter integer SYM_W = 8,
    parameter integer MAXLEN = 12,
    parameter integer W = 64
) (
    input  wire                          clk,
    input  wire                          rst,

    output wire                          cfg_ready,
    input  wire                          cfg_len_we,
    input  wire [$clog2(MAXLEN+1)-1:0]    cfg_len,
    input  wire [MAXLEN-1:0]             cfg_first_code,
    input  wire [SYM_W-1:0]              cfg_first_symbol,
    input  wire [SYM_W:0]                cfg_count,
    input  wire                          cfg_symbol_we,
    input  wire [SYM_W-1:0]              cfg_symbol_index,
    input  wire [SYM_W-1:0]              cfg_symbol,

    input  wire                          s_valid,
    output wire                          s_ready,
    input  wire [W-1:0]                  s_data,
    input  wire [$clog2(W+1)-1:0]         s_bits,
    input  wire                          s_last,

    output reg                           m_valid,
    input  wire                          m_ready,
    output reg  [SYM_W-1:0]              m_symbol,
    output reg                           m_has_symbol,
    output reg                           m_last,
    output reg                           m_error
);
    localparam integer LEN_W = $clog2(MAXLEN + 1);
    localparam integer VBIT_W = $clog2(W + 1);
    localparam integer RES_W = W + MAXLEN;
    localparam integer COUNT_W = $clog2(RES_W + 1);
    localparam integer COMPARE_W = ((MAXLEN > SYM_W) ? MAXLEN : SYM_W) + 1;
    localparam [VBIT_W-1:0] FULL_WORD = W[VBIT_W-1:0];
    localparam [COUNT_W-1:0] MAX_CODE = MAXLEN[COUNT_W-1:0];

    reg [SYM_W-1:0] symbols [0:(1 << SYM_W)-1];
    reg [RES_W-1:0] reservoir;
    reg [COUNT_W-1:0] buffered_bits;
    reg block_open;
    reg saw_last;
    reg dropping;

    wire input_fire;
    wire bad_word;
    wire count_out_of_range;
    wire terminal_fire;
    wire can_emit;
    wire match_found;
    wire [LEN_W-1:0] match_length;
    wire [SYM_W-1:0] match_index;
    wire [COUNT_W-1:0] match_bits;
    wire bad_prefix;
    wire emit_symbol;
    wire emit_last_symbol;
    wire emit_empty;
    wire emit_error;
    wire close_word;
    wire [COUNT_W-1:0] refill_bits;
    wire [COUNT_W-1:0] remaining_bits;
    wire [COUNT_W-1:0] incoming_bits;
    wire [RES_W-1:0] shifted_data;
    wire [RES_W-1:0] incoming_data;

    assign cfg_ready = !rst && !block_open;
    // A match with following bits can consume even without a new input word.
    assign refill_bits = buffered_bits - ((can_emit && match_found && buffered_bits > match_bits)
                                          ? match_bits : {COUNT_W{1'b0}});
    assign s_ready = !rst && !saw_last && (dropping || refill_bits <= MAX_CODE)
                     && !(cfg_ready && (cfg_len_we || cfg_symbol_we));
    assign input_fire = s_valid && s_ready;
    assign bad_word = input_fire && (count_out_of_range || (!s_last && s_bits != FULL_WORD));
    assign close_word = input_fire && s_last && !bad_word && (s_bits == 0);

    generate
        if (FULL_WORD == {VBIT_W{1'b1}}) begin : g_full_count_range
            assign count_out_of_range = 1'b0;
        end else begin : g_limited_count_range
            assign count_out_of_range = s_bits > FULL_WORD;
        end
    endgenerate

    assign terminal_fire = m_valid && m_ready && m_last;
    assign can_emit = (!m_valid || m_ready) && !(m_valid && m_last);
    assign match_bits = {{(COUNT_W-LEN_W){1'b0}}, match_length};
    assign bad_prefix = !match_found && ((buffered_bits >= MAX_CODE)
                                         || (saw_last && buffered_bits != 0));
    // A candidate final symbol needs a following word, which can be an empty close.
    assign emit_symbol = can_emit && !dropping && match_found
                         && ((buffered_bits > match_bits) || saw_last || (input_fire && !bad_word));
    assign emit_last_symbol = emit_symbol && (buffered_bits == match_bits) && (saw_last || close_word);
    assign emit_empty = can_emit && saw_last && !dropping && (buffered_bits == 0);
    assign emit_error = can_emit && saw_last && (dropping || bad_prefix);

    assign remaining_bits = buffered_bits - (emit_symbol ? match_bits : {COUNT_W{1'b0}});
    assign incoming_bits = input_fire && !dropping && !bad_word
                           ? {{(COUNT_W-VBIT_W){1'b0}}, s_bits} : {COUNT_W{1'b0}};
    assign shifted_data = reservoir << (emit_symbol ? match_length : {LEN_W{1'b0}});
    assign incoming_data = (incoming_bits != 0)
                           ? ({s_data, {MAXLEN{1'b0}}} >> remaining_bits) : {RES_W{1'b0}};

    always @(posedge clk) begin
        if (cfg_ready && cfg_symbol_we) symbols[cfg_symbol_index] <= cfg_symbol;
    end

    always @(posedge clk) begin
        if (rst || terminal_fire) begin
            reservoir <= {RES_W{1'b0}};
            buffered_bits <= {COUNT_W{1'b0}};
            block_open <= 1'b0;
            saw_last <= 1'b0;
            dropping <= 1'b0;
        end else begin
            if (input_fire) begin
                block_open <= 1'b1;
                saw_last <= s_last;
            end
            if (dropping || bad_word || bad_prefix) begin
                dropping <= 1'b1;
                reservoir <= {RES_W{1'b0}};
                buffered_bits <= {COUNT_W{1'b0}};
            end else begin
                reservoir <= shifted_data | incoming_data;
                buffered_bits <= remaining_bits + incoming_bits;
            end
        end
    end

    always @(posedge clk) begin
        if (rst) begin
            m_valid <= 1'b0;
            m_symbol <= {SYM_W{1'b0}};
            m_has_symbol <= 1'b0;
            m_last <= 1'b0;
            m_error <= 1'b0;
        end else if (!m_valid || m_ready) begin
            m_valid <= emit_symbol || emit_empty || emit_error;
            m_symbol <= emit_symbol ? symbols[match_index] : {SYM_W{1'b0}};
            m_has_symbol <= emit_symbol;
            m_last <= emit_last_symbol || emit_empty || emit_error;
            m_error <= emit_error;
        end
    end

    reg [MAXLEN-1:0] first_code [1:MAXLEN];
    // The table is stored in the form the decoder compares with: the codes of one
    // length are first_code <= code < code_limit, and the symbol index of a code is
    // code + index_base. Both sums are taken once, when the table is written.
    reg [COMPARE_W-1:0] code_limit [1:MAXLEN];
    reg [SYM_W-1:0] index_base [1:MAXLEN];
    wire [COMPARE_W-1:0] cfg_first_extended;
    wire [SYM_W-1:0] cfg_first_low;
    wire [COMPARE_W-1:0] prefix [1:MAXLEN];
    wire [SYM_W-1:0] prefix_low [1:MAXLEN];
    wire [SYM_W-1:0] index [1:MAXLEN];
    wire [MAXLEN:1] matched;
    wire [MAXLEN:1] length_bits [0:LEN_W-1];
    wire [MAXLEN:1] index_bits [0:SYM_W-1];

    assign match_found = |matched;
    assign cfg_first_extended = {{(COMPARE_W-MAXLEN){1'b0}}, cfg_first_code};
    assign cfg_first_low = cfg_first_extended[SYM_W-1:0];

    genvar length, bit_idx;
    generate
        for (length = 1; length <= MAXLEN; length = length + 1) begin : g_length
            always @(posedge clk) begin
                if (rst) begin
                    first_code[length] <= {MAXLEN{1'b0}};
                    code_limit[length] <= {COMPARE_W{1'b0}};
                    index_base[length] <= {SYM_W{1'b0}};
                end else if (cfg_ready && cfg_len_we && cfg_len == length[LEN_W-1:0]) begin
                    first_code[length] <= cfg_first_code;
                    code_limit[length] <= cfg_first_extended + {{(COMPARE_W-SYM_W-1){1'b0}}, cfg_count};
                    index_base[length] <= cfg_first_symbol - cfg_first_low;
                end
            end

            assign prefix[length] = {{(COMPARE_W-length){1'b0}}, reservoir[RES_W-1 -: length]};
            assign prefix_low[length] = prefix[length][SYM_W-1:0];
            assign index[length] = index_base[length] + prefix_low[length];
            assign matched[length] = (buffered_bits >= length[COUNT_W-1:0])
                                     && (prefix[length] >= {{(COMPARE_W-MAXLEN){1'b0}}, first_code[length]})
                                     && (prefix[length] < code_limit[length]);
        end

        // A prefix code has at most one matching length. Reduce the
        // decoded candidates in parallel for the consume and symbol paths.
        for (bit_idx = 0; bit_idx < LEN_W; bit_idx = bit_idx + 1) begin : g_match_length
            for (length = 1; length <= MAXLEN; length = length + 1) begin : g_length_bit
                assign length_bits[bit_idx][length] = matched[length] && length[bit_idx];
            end
            assign match_length[bit_idx] = |length_bits[bit_idx];
        end
        for (bit_idx = 0; bit_idx < SYM_W; bit_idx = bit_idx + 1) begin : g_match_index
            for (length = 1; length <= MAXLEN; length = length + 1) begin : g_index_bit
                assign index_bits[bit_idx][length] = matched[length] && index[length][bit_idx];
            end
            assign match_index[bit_idx] = |index_bits[bit_idx];
        end
    endgenerate
endmodule

`default_nettype wire
