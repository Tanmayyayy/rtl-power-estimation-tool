// Two copies of the same counter with different widths. Needs counter.v.
module two_counters (
    input  wire        clk,
    input  wire        rst,
    input  wire        en,
    output wire [7:0]  small_count,
    output wire [15:0] big_count
);
    counter              u_small (.clk(clk), .rst(rst), .en(en), .count(small_count));
    counter #(.WIDTH(16)) u_big  (.clk(clk), .rst(rst), .en(en), .count(big_count));
endmodule
