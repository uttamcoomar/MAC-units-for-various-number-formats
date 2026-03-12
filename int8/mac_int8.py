"""
INT8 Multiply-Accumulate Unit
=============================

Signed 8-bit operands, 32-bit signed accumulator.
Two-stage pipeline:
  Stage 1: registered multiply  (8 x 8 → 16-bit signed product)
  Stage 2: registered accumulate (16 + 32 → 32-bit signed sum)

Latency: 2 clock cycles from (a, b) input to updated accumulator.
The 'valid' output goes high 2 cycles after the first enabled input.

This is the baseline — the simplest MAC unit in the comparison.
Every other format will be compared against this in terms of
additional LUTs, registers, and critical path overhead.
"""

from myhdl import (
    block, Signal, intbv, always_seq,
    ResetSignal, always_comb
)


@block
def mac_int8(clk, rst, en, a, b, acc, valid):
    """
    Ports
    -----
    clk   : in  — clock
    rst   : in  — synchronous active-high reset
    en    : in  — accumulate enable
    a     : in  — signed 8-bit operand  (intbv, min=-128, max=128)
    b     : in  — signed 8-bit operand  (intbv, min=-128, max=128)
    acc   : out — signed 32-bit accumulator (intbv, min=-2**31, max=2**31)
    valid : out — high when accumulator holds a valid result
    """

    # --- Stage 1 registers: multiply ---
    product_reg = Signal(intbv(0, min=-2**15, max=2**15))
    en_stage1 = Signal(bool(0))

    # --- Stage 2: valid tracking ---
    valid_reg = Signal(bool(0))

    @always_seq(clk.posedge, reset=rst)
    def stage1_multiply():
        """Register the product of a and b."""
        if en:
            product_reg.next = a * b
            en_stage1.next = True
        else:
            en_stage1.next = False

    @always_seq(clk.posedge, reset=rst)
    def stage2_accumulate():
        """Add registered product to running accumulator."""
        if en_stage1:
            acc.next = acc + product_reg
            valid_reg.next = True

    @always_comb
    def drive_valid():
        valid.next = valid_reg

    return stage1_multiply, stage2_accumulate, drive_valid


# ---- Verilog conversion entry point ----

def convert():
    """Convert INT8 MAC to Verilog for Yosys synthesis."""
    clk = Signal(bool(0))
    rst = ResetSignal(0, active=1, isasync=False)
    en = Signal(bool(0))
    a = Signal(intbv(0, min=-128, max=128))
    b = Signal(intbv(0, min=-128, max=128))
    acc = Signal(intbv(0, min=-2**31, max=2**31))
    valid = Signal(bool(0))

    inst = mac_int8(clk, rst, en, a, b, acc, valid)
    inst.convert(hdl='Verilog')
    print("Converted to Verilog: mac_int8.v")


if __name__ == "__main__":
    convert()
