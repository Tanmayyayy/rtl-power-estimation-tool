// 8-bit combinational ALU: add, sub, and, or, xor, not, equal, unsigned less-than.
module alu #(parameter WIDTH = 8) (
    input  wire [WIDTH-1:0] a,
    input  wire [WIDTH-1:0] b,
    input  wire [2:0]       op,
    output reg  [WIDTH-1:0] y,
    output wire             zero
);
    always @(*)
        case (op)
            3'd0: y = a + b;
            3'd1: y = a - b;
            3'd2: y = a & b;
            3'd3: y = a | b;
            3'd4: y = a ^ b;
            3'd5: y = ~a;
            3'd6: y = {{(WIDTH-1){1'b0}}, a == b};
            3'd7: y = {{(WIDTH-1){1'b0}}, a < b};
        endcase
    assign zero = ~|y;
endmodule
