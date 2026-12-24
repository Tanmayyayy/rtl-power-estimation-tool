// 8-bit up counter: synchronous reset, enable.
module counter #(parameter WIDTH = 8) (
    input  wire             clk,
    input  wire             rst,
    input  wire             en,
    output reg  [WIDTH-1:0] count
);
    always @(posedge clk)
        if (rst)     count <= {WIDTH{1'b0}};
        else if (en) count <= count + 1'b1;
endmodule
