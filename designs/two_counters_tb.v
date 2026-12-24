// Resets both counters, then lets them run with the enable on for three cycles in four.
`timescale 1ns/1ps
module two_counters_tb;
    reg clk = 0, rst = 1, en = 0;
    wire [7:0]  small_count;
    wire [15:0] big_count;
    integer i;

    two_counters dut (.clk(clk), .rst(rst), .en(en), .small_count(small_count), .big_count(big_count));
    always #5 clk = ~clk;

    initial begin
        repeat (2) @(negedge clk);
        rst = 0;
        for (i = 0; i < 1000; i = i + 1) begin
            en = (i % 4) != 0;
            @(negedge clk);
        end
        $finish;
    end
endmodule
