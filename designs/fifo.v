// Synchronous FIFO, 8 words of 8 bits, synchronous reset.
module fifo #(parameter WIDTH = 8, parameter DEPTH_LOG2 = 3) (
    input  wire             clk,
    input  wire             rst,
    input  wire             write,
    input  wire             read,
    input  wire [WIDTH-1:0] din,
    output wire [WIDTH-1:0] dout,
    output wire             full,
    output wire             empty
);
    reg [WIDTH-1:0]    mem [0:(1<<DEPTH_LOG2)-1];
    reg [DEPTH_LOG2:0] wptr, rptr;     // the extra bit tells full from empty

    assign empty = wptr == rptr;
    assign full  = wptr == {~rptr[DEPTH_LOG2], rptr[DEPTH_LOG2-1:0]};
    assign dout  = mem[rptr[DEPTH_LOG2-1:0]];

    always @(posedge clk) begin
        if (write && !full) mem[wptr[DEPTH_LOG2-1:0]] <= din;
        if (rst) begin
            wptr <= 0;
            rptr <= 0;
        end else begin
            if (write && !full) wptr <= wptr + 1'b1;
            if (read && !empty) rptr <= rptr + 1'b1;
        end
    end
endmodule
