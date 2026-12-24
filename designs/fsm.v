// Traffic-light controller: four states with a timer, asynchronous reset.
module fsm (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       car_waiting,
    output reg  [2:0] main_light,   // red, yellow, green
    output reg  [2:0] side_light
);
    localparam MAIN_GO = 2'd0, MAIN_SLOW = 2'd1, SIDE_GO = 2'd2, SIDE_SLOW = 2'd3;
    reg [1:0] state, next;
    reg [3:0] timer;

    always @(*) begin
        next = state;
        case (state)
            MAIN_GO:   if (car_waiting && timer >= 4'd9) next = MAIN_SLOW;
            MAIN_SLOW: if (timer == 4'd2) next = SIDE_GO;
            SIDE_GO:   if (!car_waiting || timer == 4'd9) next = SIDE_SLOW;
            SIDE_SLOW: if (timer == 4'd2) next = MAIN_GO;
        endcase
    end

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            state <= MAIN_GO;
            timer <= 4'd0;
        end else begin
            state <= next;
            if (next != state)      timer <= 4'd0;
            else if (timer != 4'hF) timer <= timer + 4'd1;
        end

    always @(*) begin
        main_light = 3'b100;
        side_light = 3'b100;
        case (state)
            MAIN_GO:   main_light = 3'b001;
            MAIN_SLOW: main_light = 3'b010;
            SIDE_GO:   side_light = 3'b001;
            SIDE_SLOW: side_light = 3'b010;
        endcase
    end
endmodule
