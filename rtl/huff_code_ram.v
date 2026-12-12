// SPDX-License-Identifier: MIT
`timescale 1ns / 1ps
`default_nettype none

module huff_code_ram #(
    parameter integer ADDR_W = 8,
    parameter integer ENTRY_W = 16
) (
    input  wire               clk,
    input  wire               wr_en,
    input  wire [ADDR_W-1:0]  wr_addr,
    input  wire [ENTRY_W-1:0] wr_data,
    input  wire               rd_en,
    input  wire [ADDR_W-1:0]  rd_addr,
    output reg  [ENTRY_W-1:0] rd_data
);
    reg [ENTRY_W-1:0] entries [0:(1 << ADDR_W)-1];

    always @(posedge clk) begin
        if (wr_en) entries[wr_addr] <= wr_data;
        if (rd_en) rd_data <= entries[rd_addr];
    end
endmodule

`default_nettype wire
