// Multiply-accumulate: adds a x b to a running sum. Needs multiplier.v.
module mac (
    input  wire        clk,
    input  wire        rst,
    input  wire [7:0]  a,
    input  wire [7:0]  b,
    output reg  [19:0] sum
);
    wire [15:0] product;

    multiplier u_mul (.clk(clk), .a(a), .b(b), .product(product));

    always @(posedge clk)
        if (rst) sum <= 20'd0;
        else     sum <= sum + product;
endmodule
