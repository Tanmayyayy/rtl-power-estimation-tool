// Sends random samples in three cycles of four and changes the operation every 16 cycles.
`timescale 1ns/1ps
module dsp_tb;
    reg clk = 0, rst = 1, write = 0;
    reg [7:0] din = 0, gain0 = 8'd3, gain1 = 8'd100;
    reg [2:0] op = 0;
    wire [19:0] result;
    wire full;
    integer i;

    dsp dut (.clk(clk), .rst(rst), .write(write), .din(din), .gain0(gain0), .gain1(gain1),
             .op(op), .result(result), .full(full));
    always #5 clk = ~clk;

    initial begin
        repeat (4) @(negedge clk);
        rst = 0;
        for (i = 0; i < 2000; i = i + 1) begin
            write = (i % 4) != 0;
            din   = $random;
            if (i % 16 == 0) op = op + 1;
            @(negedge clk);
        end
        $finish;
    end
endmodule
