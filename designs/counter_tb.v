// Resets the counter, then lets it run with the enable on for three cycles in four.
`timescale 1ns/1ps
module counter_tb;
    reg clk = 0, rst = 1, en = 0;
    wire [7:0] count;
    integer i;

    counter dut (.clk(clk), .rst(rst), .en(en), .count(count));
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
