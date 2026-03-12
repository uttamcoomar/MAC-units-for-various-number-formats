module tb_mac_posit8;

reg clk;
reg rst;
reg en;
reg [7:0] a;
reg [7:0] b;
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

mac_posit8 dut(
    clk,
    rst,
    en,
    a,
    b,
    acc,
    valid
);

endmodule
