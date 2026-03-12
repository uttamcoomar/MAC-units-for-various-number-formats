// uart_rx.v
// 8N1 UART Receiver
// 25 MHz clock, 115200 baud

module uart_rx (
    input  wire       clk,
    input  wire       rst,
    input  wire       rx,
    output reg  [7:0] data,
    output reg        valid
);

    // 25,000,000 / 115,200 = 217 clocks per bit
    parameter CLKS_PER_BIT = 217;

    // State machine
    parameter IDLE    = 2'd0;
    parameter START   = 2'd1;
    parameter DATA    = 2'd2;
    parameter STOP    = 2'd3;

    reg [1:0]  state    = IDLE;
    reg [7:0]  clk_cnt  = 0;
    reg [2:0]  bit_idx  = 0;
    reg [7:0]  rx_shift = 0;

    always @(posedge clk) begin
        valid <= 1'b0;
        if (rst) begin
            state   <= IDLE;
            clk_cnt <= 0;
            bit_idx <= 0;
        end else begin
            case (state)
                IDLE: begin
                    if (rx == 1'b0) begin   // start bit detected
                        clk_cnt <= 0;
                        state   <= START;
                    end
                end

                START: begin
                    // sample in middle of start bit
                    if (clk_cnt == (CLKS_PER_BIT/2)) begin
                        if (rx == 1'b0) begin
                            clk_cnt <= 0;
                            state   <= DATA;
                            bit_idx <= 0;
                        end else begin
                            state <= IDLE;  // false start
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 1;
                    end
                end

                DATA: begin
                    if (clk_cnt == CLKS_PER_BIT - 1) begin
                        clk_cnt            <= 0;
                        rx_shift[bit_idx]  <= rx;
                        if (bit_idx == 7) begin
                            state <= STOP;
                        end else begin
                            bit_idx <= bit_idx + 1;
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 1;
                    end
                end

                STOP: begin
                    if (clk_cnt == CLKS_PER_BIT - 1) begin
                        data    <= rx_shift;
                        valid   <= 1'b1;
                        state   <= IDLE;
                        clk_cnt <= 0;
                    end else begin
                        clk_cnt <= clk_cnt + 1;
                    end
                end

                default: state <= IDLE;
            endcase
        end
    end

endmodule
