module tb_mac_mxfp8;

reg clk;
reg rst;
reg en;
reg [7:0] a;
reg [7:0] b;
reg [7:0] scale_a;
reg [7:0] scale_b;
wire [31:0] acc;
wire valid;

initial begin
    $from_myhdl(
        clk,
        rst,
        en,
        a,
        b,
        scale_a,
        scale_b
    );
    $to_myhdl(
        acc,
        valid
    );
end

mac_mxfp8 dut(
    clk,
    rst,
    en,
    a,
    b,
    scale_a,
    scale_b,
    acc,
    valid
);

endmodule
