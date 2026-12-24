// Small signal-processing block with three levels of modules:
//   dsp -> fifo, mac (twice), alu     mac -> multiplier
// Needs fifo.v, mac.v, multiplier.v and alu.v.
module dsp (
    input  wire        clk,
    input  wire        rst,
    input  wire        write,
    input  wire [7:0]  din,
    input  wire [7:0]  gain0,
    input  wire [7:0]  gain1,
    input  wire [2:0]  op,
    output reg  [19:0] result,
    output wire        full
);
    wire [7:0]  stored;
    wire        empty;
    wire [7:0]  sample = empty ? 8'd0 : stored;
    wire [19:0] sum0, sum1, combined;

    fifo u_fifo (.clk(clk), .rst(rst), .write(write), .read(!empty), .din(din),
                 .dout(stored), .full(full), .empty(empty));
    mac  u_mac0 (.clk(clk), .rst(rst), .a(sample), .b(gain0), .sum(sum0));
    mac  u_mac1 (.clk(clk), .rst(rst), .a(sample), .b(gain1), .sum(sum1));
    alu #(.WIDTH(20)) u_alu (.a(sum0), .b(sum1), .op(op), .y(combined), .zero());

    always @(posedge clk) result <= combined;
endmodule
