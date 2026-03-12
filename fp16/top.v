// top.v — FP16 MAC UART wrapper (pipeline counter fix)
// Receive: 4 bytes — a[15:8], a[7:0], b[15:8], b[7:0]
// Transmit: 4 bytes — acc[31:24..7:0]
// Send 'R' to reset accumulator

module top (
    input  wire clk,
    input  wire uart_rx_pin,
    output wire uart_tx_pin,
    output wire [7:0] led
);
    reg [7:0] rst_cnt = 8'hFF;
    reg       mac_rst = 1'b0;
    wire      rst     = (rst_cnt != 0);
    always @(posedge clk) begin
        if (rst_cnt != 0) rst_cnt <= rst_cnt - 1;
    end

    wire [7:0] rx_data;
    wire       rx_valid;
    uart_rx rx_inst (.clk(clk),.rst(rst),.rx(uart_rx_pin),.data(rx_data),.valid(rx_valid));

    reg  [7:0] tx_data  = 0;
    reg        tx_start = 0;
    wire       tx_busy;
    uart_tx tx_inst (.clk(clk),.rst(rst),.data(tx_data),.start(tx_start),.tx(uart_tx_pin),.busy(tx_busy));

    reg        en = 1'b0;
    reg [15:0] a  = 16'd0;
    reg [15:0] b  = 16'd0;
    wire [31:0] acc;
    wire        valid;

    mac_fp16 mac_inst (.clk(clk),.rst(rst|mac_rst),.en(en),.a(a),.b(b),.acc(acc),.valid(valid));

    parameter RX_A_HIGH  = 3'd0;
    parameter RX_A_LOW   = 3'd1;
    parameter RX_B_HIGH  = 3'd2;
    parameter RX_B_LOW   = 3'd3;
    parameter WAIT_VALID = 3'd4;
    parameter TX_RESULT  = 3'd5;

    reg [2:0] state    = RX_A_HIGH;
    reg [1:0] tx_byte  = 2'd0;
    reg [3:0] tx_wait  = 4'd0;
    reg [2:0] pipe_cnt = 3'd0;

    always @(posedge clk) begin
        en       <= 1'b0;
        tx_start <= 1'b0;
        mac_rst  <= 1'b0;
        if (rst) begin
            state <= RX_A_HIGH; tx_byte <= 0; tx_wait <= 0; pipe_cnt <= 0;
        end else begin
            case (state)
                RX_A_HIGH: begin
                    if (rx_valid) begin
                        if (rx_data == 8'h52) begin mac_rst <= 1'b1; state <= RX_A_HIGH; end
                        else begin a[15:8] <= rx_data; state <= RX_A_LOW; end
                    end
                end
                RX_A_LOW:  if (rx_valid) begin a[7:0]  <= rx_data; state <= RX_B_HIGH; end
                RX_B_HIGH: if (rx_valid) begin b[15:8] <= rx_data; state <= RX_B_LOW;  end
                RX_B_LOW: begin
                    if (rx_valid) begin
                        b[7:0] <= rx_data; en <= 1'b1;
                        pipe_cnt <= 3'd0; state <= WAIT_VALID;
                    end
                end
                // 3-stage pipeline — wait 4 cycles
                WAIT_VALID: begin
                    pipe_cnt <= pipe_cnt + 1;
                    if (pipe_cnt >= 3'd4) begin tx_byte <= 0; tx_wait <= 0; state <= TX_RESULT; end
                end
                TX_RESULT: begin
                    if (!tx_busy && !tx_start && tx_wait == 0) begin
                        case (tx_byte)
                            2'd0: tx_data <= acc[31:24];
                            2'd1: tx_data <= acc[23:16];
                            2'd2: tx_data <= acc[15:8];
                            2'd3: tx_data <= acc[7:0];
                        endcase
                        tx_start <= 1'b1;
                        if (tx_byte == 2'd3) begin tx_byte <= 0; state <= RX_A_HIGH; end
                        else begin tx_byte <= tx_byte + 1; tx_wait <= 4'd15; end
                    end else if (tx_wait > 0) tx_wait <= tx_wait - 1;
                end
            endcase
        end
    end

    assign led[7]   = valid;
    assign led[6]   = (state != RX_A_HIGH);
    assign led[5:0] = acc[5:0];
endmodule
