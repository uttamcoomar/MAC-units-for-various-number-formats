// top.v — LNS8 MAC UART wrapper
// Receive:  2 bytes — a[7:0], b[7:0]
// Transmit: 2 bytes — acc[15:8], acc[7:0]
// Send 'R' (0x52) to reset accumulator; no TX response

module top (
    input  wire       clk,
    input  wire       uart_rx_pin,
    output wire       uart_tx_pin,
    output wire [7:0] led
);

    // ----------------------------------------------------------------
    // Power-on reset (255 cycles, matches FP16 reference)
    // ----------------------------------------------------------------
    reg [7:0] rst_cnt = 8'hFF;
    reg       mac_rst = 1'b0;
    wire      rst     = (rst_cnt != 0);
    always @(posedge clk) begin
        if (rst_cnt != 0) rst_cnt <= rst_cnt - 1;
    end

    // ----------------------------------------------------------------
    // UART RX
    // ----------------------------------------------------------------
    wire [7:0] rx_data;
    wire       rx_valid;
    uart_rx rx_inst (.clk(clk), .rst(rst), .rx(uart_rx_pin),
                     .data(rx_data), .valid(rx_valid));

    // ----------------------------------------------------------------
    // UART TX
    // ----------------------------------------------------------------
    reg  [7:0] tx_data  = 0;
    reg        tx_start = 0;
    wire       tx_busy;
    uart_tx tx_inst (.clk(clk), .rst(rst), .data(tx_data),
                     .start(tx_start), .tx(uart_tx_pin), .busy(tx_busy));

    // ----------------------------------------------------------------
    // MAC unit
    // ----------------------------------------------------------------
    reg        en  = 1'b0;
    reg  [7:0] a   = 8'h00;
    reg  [7:0] b   = 8'h00;
    wire [15:0] acc;
    wire        valid;
    mac_lns8 mac_inst (.clk(clk), .rst(rst | mac_rst),
                       .en(en), .a(a), .b(b), .acc(acc), .valid(valid));

    // ----------------------------------------------------------------
    // FSM
    // ----------------------------------------------------------------
    parameter RX_A      = 3'd0;   // wait for byte_a (or 'R')
    parameter RX_B      = 3'd1;   // wait for byte_b, pulse en
    parameter WAIT_PIPE = 3'd2;   // wait for 3-stage pipeline
    parameter TX_RESULT = 3'd3;   // send acc[15:8] then acc[7:0]

    reg [2:0] state    = RX_A;
    reg [0:0] tx_byte  = 1'd0;   // 0 = high byte, 1 = low byte
    reg [3:0] tx_wait  = 4'd0;   // inter-byte guard (matches FP16 pattern)
    reg [2:0] pipe_cnt = 3'd0;

    always @(posedge clk) begin
        en       <= 1'b0;
        tx_start <= 1'b0;
        mac_rst  <= 1'b0;
        if (rst) begin
            state    <= RX_A;
            tx_byte  <= 0;
            tx_wait  <= 0;
            pipe_cnt <= 0;
        end else begin
            case (state)

                // ---- Wait for first byte ----
                RX_A: begin
                    if (rx_valid) begin
                        if (rx_data == 8'h52) begin  // 'R': single-cycle mac reset
                            mac_rst <= 1'b1;
                            state   <= RX_A;
                        end else begin
                            a     <= rx_data;
                            state <= RX_B;
                        end
                    end
                end

                // ---- Wait for second byte, then pulse en ----
                RX_B: begin
                    if (rx_valid) begin
                        b        <= rx_data;
                        en       <= 1'b1;
                        pipe_cnt <= 3'd0;
                        state    <= WAIT_PIPE;
                    end
                end

                // ---- Count through 3-stage pipeline ----
                // en=1 is registered at posedge of the first cycle here.
                // Stage 1 latches at pipe_cnt=0 (en=1).
                // Stage 2 latches at pipe_cnt=1 (s1_en=1).
                // Stage 3 latches at pipe_cnt=2 (s2_en=1); acc regs updated.
                // acc combinational output is valid at pipe_cnt=3.
                // Transition at pipe_cnt>=4 (one extra cycle of margin,
                // matching FP16 reference: "pipe_cnt >= 3'd4").
                WAIT_PIPE: begin
                    pipe_cnt <= pipe_cnt + 1;
                    if (pipe_cnt >= 3'd4) begin
                        tx_byte <= 0;
                        tx_wait <= 0;
                        state   <= TX_RESULT;
                    end
                end

                // ---- Send acc[15:8] then acc[7:0] ----
                // Guard: !tx_busy && !tx_start && tx_wait==0.
                // !tx_start prevents the 1-cycle window where tx_busy
                // is still 0 but uart_tx has already been asked to transmit
                // (it sees start=1 and raises busy one cycle later).
                TX_RESULT: begin
                    if (!tx_busy && !tx_start && tx_wait == 0) begin
                        tx_data  <= tx_byte ? acc[7:0] : acc[15:8];
                        tx_start <= 1'b1;
                        if (tx_byte == 1'b1) begin
                            tx_byte <= 0;
                            state   <= RX_A;       // both bytes sent
                        end else begin
                            tx_byte <= 1'b1;
                            tx_wait <= 4'd15;      // inter-byte guard
                        end
                    end else if (tx_wait > 0) begin
                        tx_wait <= tx_wait - 1;
                    end
                end

            endcase
        end
    end

    // ----------------------------------------------------------------
    // LED debug: show lower byte of accumulated result
    // ----------------------------------------------------------------
    assign led = acc[7:0];

endmodule
