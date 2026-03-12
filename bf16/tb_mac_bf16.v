module tb_mac_bf16;

reg clk;
reg rst;
reg en;
reg [15:0] a;
reg [15:0] b;
wire [31:0] acc;
wire valid;

initial begin
    $from_myhdl(
        clk,
        rst,
        en,
        a,
        b
    );
    $to_myhdl(
        acc,
        valid
    );
end

mac_bf16 dut(
    clk,
    rst,
    en,
    a,
    b,
    acc,
    valid
);

endmodule
