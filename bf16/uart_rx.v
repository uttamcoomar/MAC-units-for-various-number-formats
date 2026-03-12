// UART Receiver - 8N1
// Active-high rx_valid pulse for one clock cycle when byte is ready

module uart_rx #(
    parameter CLK_FREQ = 25_000_000,
    parameter BAUD     = 115_200
)(
    input  wire       clk,
    input  wire       rst,
    input  wire       rx,
    output reg  [7:0] rx_data,
    output reg        rx_valid
);

    localparam CLKS_PER_BIT = CLK_FREQ / BAUD;

    localparam S_IDLE  = 2'd0,
               S_START = 2'd1,
               S_DATA  = 2'd2,
               S_STOP  = 2'd3;

    reg [1:0]  state;
    reg [15:0] clk_cnt;
    reg [2:0]  bit_idx;
    reg [7:0]  shift;
    reg        rx_r1, rx_r2; // double-flop synchronizer

    always @(posedge clk) begin
        rx_r1 <= rx;
        rx_r2 <= rx_r1;
    end

    always @(posedge clk) begin
        if (rst) begin
            state    <= S_IDLE;
            clk_cnt  <= 0;
            bit_idx  <= 0;
            rx_data  <= 0;
            rx_valid <= 0;
            shift    <= 0;
        end else begin
            rx_valid <= 0;
            case (state)
                S_IDLE: begin
                    if (rx_r2 == 0) begin // start bit detected
                        state   <= S_START;
                        clk_cnt <= 0;
                    end
                end

                S_START: begin // sample mid-bit to confirm start
                    if (clk_cnt == (CLKS_PER_BIT / 2) - 1) begin
                        if (rx_r2 == 0) begin
                            state   <= S_DATA;
                            clk_cnt <= 0;
                            bit_idx <= 0;
                        end else begin
                            state <= S_IDLE; // false start
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 1;
                    end
                end

                S_DATA: begin
                    if (clk_cnt == CLKS_PER_BIT - 1) begin
                        clk_cnt <= 0;
                        shift   <= {rx_r2, shift[7:1]}; // LSB first
                        if (bit_idx == 7) begin
                            state <= S_STOP;
                        end else begin
                            bit_idx <= bit_idx + 1;
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 1;
                    end
                end

                S_STOP: begin
                    if (clk_cnt == CLKS_PER_BIT - 1) begin
                        rx_data  <= shift;
                        rx_valid <= 1;
                        state    <= S_IDLE;
                        clk_cnt  <= 0;
                    end else begin
                        clk_cnt <= clk_cnt + 1;
                    end
                end
            endcase
        end
    end

endmodule
