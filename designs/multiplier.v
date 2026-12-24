// 8 x 8 unsigned multiplier with registered inputs and output.
module multiplier #(parameter WIDTH = 8) (
    input  wire               clk,
    input  wire [WIDTH-1:0]   a,
    input  wire [WIDTH-1:0]   b,
    output reg  [2*WIDTH-1:0] product
);
    reg [WIDTH-1:0] a_q, b_q;
    always @(posedge clk) begin
        a_q     <= a;
        b_q     <= b;
        product <= a_q * b_q;
    end
endmodule
