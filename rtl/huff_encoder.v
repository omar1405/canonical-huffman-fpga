// SPDX-License-Identifier: MIT
`timescale 1ns / 1ps
`default_nettype none

module huff_encoder #(
    parameter integer SYM_W = 8,
    parameter integer MAXLEN = 12,
    parameter integer N = 4,
    parameter integer W = 64
) (
    input  wire                       clk,
    input  wire                       rst,

    // Load exactly 2**SYM_W entries in ascending symbol order.
    input  wire [MAXLEN+$clog2(MAXLEN+1)-1:0] cfg_tdata,
    input  wire                       cfg_tvalid,
    output wire                       cfg_tready,

    input  wire [N*SYM_W-1:0]         s_tdata,
    input  wire [N-1:0]               s_tkeep,
    input  wire                       s_tvalid,
    output wire                       s_tready,
    input  wire                       s_tlast,

    output wire [W-1:0]               m_tdata,
    output wire                       m_tvalid,
    input  wire                       m_tready,
    output wire                       m_tlast,
    output wire [$clog2(W):0]         m_tvbits,

    input  wire                       clear_error,
    output reg                        error
);
    localparam integer LEN_W = $clog2(MAXLEN + 1);
    localparam integer ENTRY_W = MAXLEN + LEN_W;
    localparam [LEN_W-1:0] MAX_LENGTH = MAXLEN[LEN_W-1:0];

    reg [SYM_W-1:0] next_symbol;
    reg table_loaded;
    reg packet_open;
    reg lookup_valid;
    reg lookup_last;
    reg [N-1:0] lookup_keep;

    wire lookup_ready;
    wire cfg_fire;
    wire symbol_fire;
    wire lookup_fire;
    wire invalid_cfg;
    wire [ENTRY_W-1:0] table_word;
    wire [ENTRY_W-1:0] lookup_entry [0:N-1];
    wire [LEN_W-1:0] entry_length [0:N-1];
    wire [N*MAXLEN-1:0] pack_codes;
    wire [N*LEN_W-1:0] pack_lengths;
    wire [N-1:0] invalid_lane;

    assign cfg_tready = !rst && !packet_open && !lookup_valid;
    assign cfg_fire = cfg_tvalid && cfg_tready;
    assign table_word = invalid_cfg ? {ENTRY_W{1'b0}} : cfg_tdata;

    generate
        if (MAX_LENGTH == {LEN_W{1'b1}}) begin : g_full_length_range
            assign invalid_cfg = 1'b0;
        end else begin : g_limited_length_range
            assign invalid_cfg = cfg_tdata[ENTRY_W-1:MAXLEN] > MAX_LENGTH;
        end
    endgenerate

    // A pending reload takes priority at the next input packet boundary.
    // The lookup register drains first, so no packet sees a partial table.
    assign s_tready = !rst && table_loaded && (packet_open || !cfg_tvalid)
                      && (!lookup_valid || lookup_ready);
    assign symbol_fire = s_tvalid && s_tready;
    assign lookup_fire = lookup_valid && lookup_ready;

    always @(posedge clk) begin
        if (rst) begin
            next_symbol <= {SYM_W{1'b0}};
            table_loaded <= 1'b0;
            packet_open <= 1'b0;
            lookup_valid <= 1'b0;
            error <= 1'b0;
        end else begin
            if (cfg_fire) begin
                next_symbol <= next_symbol + 1'b1;
                table_loaded <= &next_symbol;
            end

            if (symbol_fire) begin
                packet_open <= !s_tlast;
                lookup_valid <= 1'b1;
            end else if (lookup_fire) begin
                lookup_valid <= 1'b0;
            end

            if (clear_error) error <= 1'b0;
            if ((cfg_fire && invalid_cfg)
                || (lookup_fire && (|invalid_lane))) error <= 1'b1;
        end
    end

    always @(posedge clk) begin
        if (symbol_fire) begin
            lookup_keep <= s_tkeep;
            lookup_last <= s_tlast;
        end
    end

    genvar lane;
    generate
        for (lane = 0; lane < N; lane = lane + 1) begin : g_lookup
            huff_code_ram #(.ADDR_W(SYM_W), .ENTRY_W(ENTRY_W)) u_codes (
                .clk(clk),
                .wr_en(cfg_fire),
                .wr_addr(next_symbol),
                .wr_data(table_word),
                .rd_en(symbol_fire),
                .rd_addr(s_tdata[lane*SYM_W +: SYM_W]),
                .rd_data(lookup_entry[lane])
            );

            assign entry_length[lane] = lookup_entry[lane][ENTRY_W-1:MAXLEN];
            assign invalid_lane[lane] = lookup_keep[lane] && (entry_length[lane] == 0);
            assign pack_codes[lane*MAXLEN +: MAXLEN] = lookup_entry[lane][MAXLEN-1:0];
            assign pack_lengths[lane*LEN_W +: LEN_W] =
                (lookup_keep[lane] && !invalid_lane[lane]) ? entry_length[lane] : {LEN_W{1'b0}};
        end
    endgenerate

    bit_packer #(.N(N), .L(MAXLEN), .W(W), .MSB_FIRST(1)) u_packer (
        .clk(clk),
        .rst(rst),
        .s_tdata(pack_codes),
        .s_tlen(pack_lengths),
        .s_tvalid(lookup_valid),
        .s_tready(lookup_ready),
        .s_tlast(lookup_last),
        .m_tdata(m_tdata),
        .m_tvalid(m_tvalid),
        .m_tready(m_tready),
        .m_tlast(m_tlast),
        .m_tvbits(m_tvbits)
    );
endmodule

`default_nettype wire
