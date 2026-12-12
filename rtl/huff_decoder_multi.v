// SPDX-License-Identifier: MIT
// -----------------------------------------------------------------------------
// huff_decoder_multi
//   Decode STREAMS independent canonical Huffman bitstreams side by side and
//   return their symbols in round-robin order: symbol k of a block comes from
//   stream k mod STREAMS. A sequential Huffman decoder cannot start a code
//   before it knows where the one before it ends, so one stream gives at most
//   one symbol per clock. Striping the symbols over STREAMS bitstreams at the
//   encoder removes that limit: this block returns up to STREAMS symbols per
//   clock.
//
//   Each stream has its own huff_decoder. The code table is written to all of
//   them at once through the cfg port.
//
//   Output beat: lane i of m_symbols is the next symbol of stream i, and m_keep
//   marks the lanes that hold a symbol; the other lanes are zero. Lane 0 comes
//   first. A beat is produced
//   when every stream that has not finished its block offers a symbol or its
//   end. Every beat but the last has all lanes kept. m_last closes the block,
//   and an empty block gives one beat with m_keep = 0.
//
//   m_error is set on a beat when a stream reports a decoding error, or when
//   the streams do not form a round-robin sequence (a stream ends before a
//   stream that follows it in the order, or more than one beat early). It then
//   stays set up to the beat with m_last. Discard a block whose last beat has
//   m_error.
//
//   Streams are independent at the input: a stream may deliver the words of
//   the next block while other streams still finish the current one. Load a
//   new table only when cfg_ready is high, and before any stream receives a
//   word of the block that uses it.
//
//   Parameters
//     SYM_W, MAXLEN, W  as in huff_decoder.
//     STREAMS           number of bitstreams, 1 or more.
// -----------------------------------------------------------------------------
`timescale 1ns / 1ps
`default_nettype none

module huff_decoder_multi #(
    parameter integer SYM_W = 8,
    parameter integer MAXLEN = 12,
    parameter integer W = 64,
    parameter integer STREAMS = 4
) (
    input  wire                              clk,
    input  wire                              rst,

    output wire                              cfg_ready,
    input  wire                              cfg_len_we,
    input  wire [$clog2(MAXLEN+1)-1:0]        cfg_len,
    input  wire [MAXLEN-1:0]                 cfg_first_code,
    input  wire [SYM_W-1:0]                  cfg_first_symbol,
    input  wire [SYM_W:0]                    cfg_count,
    input  wire                              cfg_symbol_we,
    input  wire [SYM_W-1:0]                  cfg_symbol_index,
    input  wire [SYM_W-1:0]                  cfg_symbol,

    input  wire [STREAMS-1:0]                s_valid,
    output wire [STREAMS-1:0]                s_ready,
    input  wire [STREAMS*W-1:0]              s_data,
    input  wire [STREAMS*$clog2(W+1)-1:0]     s_bits,
    input  wire [STREAMS-1:0]                s_last,

    output wire                              m_valid,
    input  wire                              m_ready,
    output wire [STREAMS*SYM_W-1:0]          m_symbols,
    output wire [STREAMS-1:0]                m_keep,
    output wire                              m_last,
    output wire                              m_error
);
    localparam integer VBIT_W = $clog2(W + 1);

    wire [STREAMS-1:0] lane_cfg_ready;
    wire [STREAMS-1:0] lane_valid;
    wire [STREAMS-1:0] lane_has_symbol;
    wire [STREAMS-1:0] lane_last;
    wire [STREAMS-1:0] lane_error;
    wire [STREAMS-1:0] lane_ready;
    wire [STREAMS-1:0] ordered;         // a kept lane follows only kept lanes
    reg  [STREAMS-1:0] done;            // streams that have ended in this block
    reg                error_seen;

    wire fire;
    wire mismatch;

    // The table goes to every stream in the same clock, so no stream may be busy.
    assign cfg_ready = &lane_cfg_ready;

    genvar i;
    generate
        for (i = 0; i < STREAMS; i = i + 1) begin : g_stream
            wire [SYM_W-1:0] lane_symbol;
            huff_decoder #(.SYM_W(SYM_W), .MAXLEN(MAXLEN), .W(W)) u_decoder (
                .clk(clk), .rst(rst),
                .cfg_ready(lane_cfg_ready[i]),
                .cfg_len_we(cfg_len_we && cfg_ready), .cfg_len(cfg_len),
                .cfg_first_code(cfg_first_code), .cfg_first_symbol(cfg_first_symbol),
                .cfg_count(cfg_count),
                .cfg_symbol_we(cfg_symbol_we && cfg_ready), .cfg_symbol_index(cfg_symbol_index),
                .cfg_symbol(cfg_symbol),
                .s_valid(s_valid[i]), .s_ready(s_ready[i]),
                .s_data(s_data[i*W +: W]), .s_bits(s_bits[i*VBIT_W +: VBIT_W]), .s_last(s_last[i]),
                .m_valid(lane_valid[i]), .m_ready(lane_ready[i]),
                .m_symbol(lane_symbol), .m_has_symbol(lane_has_symbol[i]),
                .m_last(lane_last[i]), .m_error(lane_error[i])
            );
            assign lane_ready[i] = fire && !done[i];
            assign m_keep[i] = !done[i] && lane_has_symbol[i];
            assign m_symbols[i*SYM_W +: SYM_W] = m_keep[i] ? lane_symbol : {SYM_W{1'b0}};
            if (i == 0) begin : g_first
                assign ordered[i] = 1'b1;
            end else begin : g_later
                assign ordered[i] = !m_keep[i] || m_keep[i-1];
            end
        end
    endgenerate

    // A stream that is done waits for the others; all the rest must offer a beat.
    assign m_valid = &(done | lane_valid);
    assign fire = m_valid && m_ready;
    assign m_last = &(done | lane_last);
    assign mismatch = !(&ordered) || (!(&m_keep) && !m_last);
    assign m_error = error_seen || mismatch || (|(lane_error & ~done));

    always @(posedge clk) begin
        if (rst) begin
            done <= {STREAMS{1'b0}};
            error_seen <= 1'b0;
        end else if (fire) begin
            if (m_last) begin
                done <= {STREAMS{1'b0}};
                error_seen <= 1'b0;
            end else begin
                done <= done | lane_last;
                error_seen <= m_error;
            end
        end
    end
endmodule

`default_nettype wire
