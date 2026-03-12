"""
Posit<8,1> Multiply-Accumulate Unit
====================================

Posit<8,1> operands (8-bit, es=1), 32-bit signed fixed-point accumulator.

Posit<8,1> bit layout (8 bits, 2's complement encoding):
  [7]       sign  (0 = positive, 1 = negative; if 1, negate to get magnitude)
  [6:?]     regime (variable-length run of same bits + terminator)
  [?]       exponent (es=1, 1 bit, if room after regime)
  [?:0]     fraction (remaining bits, if any; implicit leading 1)

Regime decoding:
  - Run of k ones  followed by 0 (or end) -> regime value =  (k - 1)
  - Run of k zeros followed by 1 (or end) -> regime value = -k
  - useed = 2^(2^es) = 2^2 = 4
  - Total scale = 2 * regime + exponent  (power of 2)
  - Value = (-1)^sign x 2^scale x (1 + fraction)

Special values:
  - 0x00 = Zero
  - 0x80 = NaR (Not a Real)

Pipeline (3 stages):
  Stage 1: Decode   - 2's complement -> sign + scale + fraction (Q1.7)
  Stage 2: Multiply - add scales, multiply fractions (8x8->16)
  Stage 3: Accumulate - convert product to Q16.16 fixed-point, add

The accumulator is a 32-bit signed integer in Q16.16 fixed-point
format (16 integer bits, 16 fractional bits).  The acc output port
carries this raw signed value reinterpreted as unsigned 32 bits.

Simplifications:
  - NaR inputs treated as zero
  - No quire; Q16.16 accumulator with saturation
  - Truncation rounding
"""

from myhdl import (
    block, Signal, intbv, always_seq, always_comb,
    ResetSignal, concat
)


@block
def mac_posit8(clk, rst, en, a, b, acc, valid):

    # ================================================================
    # Internal accumulator: 32-bit signed (Q16.16 fixed-point)
    # ================================================================
    acc_reg = Signal(intbv(0, min=-2**31, max=2**31))

    # ================================================================
    # Stage 1: Decode - combinational signals
    # ================================================================
    abs_a = Signal(intbv(0)[7:])
    abs_b = Signal(intbv(0)[7:])

    # Decoded scale (= 2*regime + exponent) for each operand
    scale_a = Signal(intbv(0, min=-14, max=14))
    scale_b = Signal(intbv(0, min=-14, max=14))

    # Decoded fraction with implicit 1 in Q1.7 format (8 bits)
    frac_a = Signal(intbv(0)[8:])
    frac_b = Signal(intbv(0)[8:])

    # Stage 1 registers
    s1_sign_a  = Signal(bool(0))
    s1_sign_b  = Signal(bool(0))
    s1_scale_a = Signal(intbv(0, min=-14, max=14))
    s1_scale_b = Signal(intbv(0, min=-14, max=14))
    s1_frac_a  = Signal(intbv(0)[8:])
    s1_frac_b  = Signal(intbv(0)[8:])
    s1_zero    = Signal(bool(0))
    s1_en      = Signal(bool(0))

    # ================================================================
    # Stage 2: Multiply - signals
    # ================================================================
    raw_frac_prod = Signal(intbv(0)[16:])

    s2_sign    = Signal(bool(0))
    s2_scale   = Signal(intbv(0, min=-30, max=30))
    s2_frac    = Signal(intbv(0)[16:])
    s2_is_zero = Signal(bool(0))
    s2_en      = Signal(bool(0))

    # ================================================================
    # Stage 3: Accumulate - signals
    # ================================================================
    prod_fixed = Signal(intbv(0, min=-2**31, max=2**31))
    next_acc   = Signal(intbv(0, min=-2**31, max=2**31))

    valid_reg = Signal(bool(0))

    # ================================================================
    # Stage 1 combinational: absolute value
    # ================================================================
    @always_comb
    def decode_abs():
        if a[7]:
            abs_a.next = (-a[8:]) & 0x7F
        else:
            abs_a.next = a[7:]

        if b[7]:
            abs_b.next = (-b[8:]) & 0x7F
        else:
            abs_b.next = b[7:]

    # ================================================================
    # Stage 1 combinational: decode operand A
    #
    # For each regime pattern we extract the exponent bit (es=1) and
    # the remaining fraction bits separately.  The fraction is packed
    # left-justified into an 8-bit Q1.7 field with implicit leading 1.
    #
    # abs_a indices: [6] [5] [4] [3] [2] [1] [0]
    #
    # Positive regime (leading 1s):
    #   10xxxxx  rgm= 0  exp=[4]  frac=[3:0]  4 frac bits
    #   110xxxx  rgm= 1  exp=[3]  frac=[2:0]  3 frac bits
    #   1110xxx  rgm= 2  exp=[2]  frac=[1:0]  2 frac bits
    #   11110xx  rgm= 3  exp=[1]  frac=[0]    1 frac bit
    #   111110x  rgm= 4  exp=[0]  frac=none
    #   1111110  rgm= 5  no exp, no frac
    #   1111111  rgm= 6  no exp, no frac  (maxpos)
    #
    # Negative regime (leading 0s):
    #   01xxxxx  rgm=-1  exp=[4]  frac=[3:0]  4 frac bits
    #   001xxxx  rgm=-2  exp=[3]  frac=[2:0]  3 frac bits
    #   0001xxx  rgm=-3  exp=[2]  frac=[1:0]  2 frac bits
    #   00001xx  rgm=-4  exp=[1]  frac=[0]    1 frac bit
    #   000001x  rgm=-5  exp=[0]  frac=none
    #   0000001  rgm=-6  no exp, no frac  (minpos)
    # ================================================================
    @always_comb
    def decode_a():
        scale_a.next = 0
        frac_a.next  = 0x80  # 1.0000000 in Q1.7

        if abs_a == 0:
            pass  # zero or NaR
        elif abs_a[6]:
            # Positive regime: count leading ones in bits [6:0]
            if not abs_a[5]:
                # 10xxxxx: rgm=0, exp=bit[4], frac=bits[3:0]
                if abs_a[4]:
                    scale_a.next = 1
                else:
                    scale_a.next = 0
                frac_a.next = concat(intbv(1)[1:], abs_a[4:0],
                                     intbv(0)[3:])
            elif not abs_a[4]:
                # 110xxxx: rgm=1, exp=bit[3], frac=bits[2:0]
                if abs_a[3]:
                    scale_a.next = 3
                else:
                    scale_a.next = 2
                frac_a.next = concat(intbv(1)[1:], abs_a[3:0],
                                     intbv(0)[4:])
            elif not abs_a[3]:
                # 1110xxx: rgm=2, exp=bit[2], frac=bits[1:0]
                if abs_a[2]:
                    scale_a.next = 5
                else:
                    scale_a.next = 4
                frac_a.next = concat(intbv(1)[1:], abs_a[2:0],
                                     intbv(0)[5:])
            elif not abs_a[2]:
                # 11110xx: rgm=3, exp=bit[1], frac=bit[0]
                if abs_a[1]:
                    scale_a.next = 7
                else:
                    scale_a.next = 6
                frac_a.next = concat(intbv(1)[1:], abs_a[1:0],
                                     intbv(0)[6:])
            elif not abs_a[1]:
                # 111110x: rgm=4, exp=bit[0], frac=none
                if abs_a[0]:
                    scale_a.next = 9
                else:
                    scale_a.next = 8
                frac_a.next = 0x80
            elif not abs_a[0]:
                # 1111110: rgm=5, no exp/frac
                scale_a.next = 10
                frac_a.next  = 0x80
            else:
                # 1111111: rgm=6, no exp/frac (maxpos)
                scale_a.next = 12
                frac_a.next  = 0x80
        else:
            # Negative regime: count leading zeros in bits [6:0]
            if abs_a[5]:
                # 01xxxxx: rgm=-1, exp=bit[4], frac=bits[3:0]
                if abs_a[4]:
                    scale_a.next = -1
                else:
                    scale_a.next = -2
                frac_a.next = concat(intbv(1)[1:], abs_a[4:0],
                                     intbv(0)[3:])
            elif abs_a[4]:
                # 001xxxx: rgm=-2, exp=bit[3], frac=bits[2:0]
                if abs_a[3]:
                    scale_a.next = -3
                else:
                    scale_a.next = -4
                frac_a.next = concat(intbv(1)[1:], abs_a[3:0],
                                     intbv(0)[4:])
            elif abs_a[3]:
                # 0001xxx: rgm=-3, exp=bit[2], frac=bits[1:0]
                if abs_a[2]:
                    scale_a.next = -5
                else:
                    scale_a.next = -6
                frac_a.next = concat(intbv(1)[1:], abs_a[2:0],
                                     intbv(0)[5:])
            elif abs_a[2]:
                # 00001xx: rgm=-4, exp=bit[1], frac=bit[0]
                if abs_a[1]:
                    scale_a.next = -7
                else:
                    scale_a.next = -8
                frac_a.next = concat(intbv(1)[1:], abs_a[1:0],
                                     intbv(0)[6:])
            elif abs_a[1]:
                # 000001x: rgm=-5, exp=bit[0], frac=none
                if abs_a[0]:
                    scale_a.next = -9
                else:
                    scale_a.next = -10
                frac_a.next = 0x80
            else:
                # 0000001: rgm=-6, no exp/frac (minpos)
                scale_a.next = -12
                frac_a.next  = 0x80

    # ================================================================
    # Stage 1 combinational: decode operand B (same logic)
    # ================================================================
    @always_comb
    def decode_b():
        scale_b.next = 0
        frac_b.next  = 0x80

        if abs_b == 0:
            pass
        elif abs_b[6]:
            if not abs_b[5]:
                if abs_b[4]:
                    scale_b.next = 1
                else:
                    scale_b.next = 0
                frac_b.next = concat(intbv(1)[1:], abs_b[4:0],
                                     intbv(0)[3:])
            elif not abs_b[4]:
                if abs_b[3]:
                    scale_b.next = 3
                else:
                    scale_b.next = 2
                frac_b.next = concat(intbv(1)[1:], abs_b[3:0],
                                     intbv(0)[4:])
            elif not abs_b[3]:
                if abs_b[2]:
                    scale_b.next = 5
                else:
                    scale_b.next = 4
                frac_b.next = concat(intbv(1)[1:], abs_b[2:0],
                                     intbv(0)[5:])
            elif not abs_b[2]:
                if abs_b[1]:
                    scale_b.next = 7
                else:
                    scale_b.next = 6
                frac_b.next = concat(intbv(1)[1:], abs_b[1:0],
                                     intbv(0)[6:])
            elif not abs_b[1]:
                if abs_b[0]:
                    scale_b.next = 9
                else:
                    scale_b.next = 8
                frac_b.next = 0x80
            elif not abs_b[0]:
                scale_b.next = 10
                frac_b.next  = 0x80
            else:
                scale_b.next = 12
                frac_b.next  = 0x80
        else:
            if abs_b[5]:
                if abs_b[4]:
                    scale_b.next = -1
                else:
                    scale_b.next = -2
                frac_b.next = concat(intbv(1)[1:], abs_b[4:0],
                                     intbv(0)[3:])
            elif abs_b[4]:
                if abs_b[3]:
                    scale_b.next = -3
                else:
                    scale_b.next = -4
                frac_b.next = concat(intbv(1)[1:], abs_b[3:0],
                                     intbv(0)[4:])
            elif abs_b[3]:
                if abs_b[2]:
                    scale_b.next = -5
                else:
                    scale_b.next = -6
                frac_b.next = concat(intbv(1)[1:], abs_b[2:0],
                                     intbv(0)[5:])
            elif abs_b[2]:
                if abs_b[1]:
                    scale_b.next = -7
                else:
                    scale_b.next = -8
                frac_b.next = concat(intbv(1)[1:], abs_b[1:0],
                                     intbv(0)[6:])
            elif abs_b[1]:
                if abs_b[0]:
                    scale_b.next = -9
                else:
                    scale_b.next = -10
                frac_b.next = 0x80
            else:
                scale_b.next = -12
                frac_b.next  = 0x80

    # ================================================================
    # Stage 1: Register decoded fields
    # ================================================================
    @always_seq(clk.posedge, reset=rst)
    def stage1_reg():
        if en:
            s1_sign_a.next  = a[7]
            s1_sign_b.next  = b[7]
            s1_scale_a.next = scale_a
            s1_scale_b.next = scale_b
            s1_frac_a.next  = frac_a
            s1_frac_b.next  = frac_b

            if a[8:] == 0 or a[8:] == 0x80 or b[8:] == 0 or b[8:] == 0x80:
                s1_zero.next = True
            else:
                s1_zero.next = False

            s1_en.next = True
        else:
            s1_en.next = False

    # ================================================================
    # Stage 2: Multiply
    # ================================================================
    @always_comb
    def stage2_product():
        raw_frac_prod.next = s1_frac_a * s1_frac_b

    @always_seq(clk.posedge, reset=rst)
    def stage2_reg():
        if s1_en:
            s2_sign.next = s1_sign_a ^ s1_sign_b

            if s1_zero:
                s2_scale.next   = 0
                s2_frac.next    = 0
                s2_is_zero.next = True
            else:
                # frac_a, frac_b are Q1.7 (8 bits each).
                # Product raw_frac_prod is Q2.14 (16 bits).
                # If bit[15] set: product >= 2.0, normalize right.
                if raw_frac_prod[15]:
                    s2_scale.next = s1_scale_a + s1_scale_b + 1
                    s2_frac.next  = raw_frac_prod  # Q2.14, msb is 1.x
                else:
                    s2_scale.next = s1_scale_a + s1_scale_b
                    s2_frac.next  = raw_frac_prod << 1  # normalize to Q1.15
                s2_is_zero.next = False

            s2_en.next = True
        else:
            s2_en.next = False

    # ================================================================
    # Stage 3: Convert product to Q16.16 fixed-point and accumulate
    #
    # Product real value = (s2_frac / 2^15) * 2^s2_scale
    #                    = s2_frac * 2^(s2_scale - 15)
    #
    # Q16.16 representation = real_value * 2^16
    #                       = s2_frac * 2^(s2_scale + 1)
    #
    # So: shift_amount = s2_scale + 1
    #   if shift_amount >= 0: fixed = frac << shift_amount
    #   if shift_amount <  0: fixed = frac >> (-shift_amount)
    # ================================================================
    @always_comb
    def compute_fixed():
        prod_fixed.next = 0

        if not s2_is_zero:
            if s2_scale >= 15:
                # Saturate to avoid overflow
                if s2_sign:
                    prod_fixed.next = -2**30
                else:
                    prod_fixed.next = 2**30 - 1
            elif s2_scale >= -1:
                # shift_amount = s2_scale + 1, range [0, 15]
                if s2_sign:
                    prod_fixed.next = -(s2_frac << (s2_scale + 1))
                else:
                    prod_fixed.next = s2_frac << (s2_scale + 1)
            elif s2_scale >= -16:
                # shift_amount negative: right shift
                # -s2_scale - 1 in range [1, 15]
                if s2_sign:
                    prod_fixed.next = -(s2_frac >> (-s2_scale - 1))
                else:
                    prod_fixed.next = s2_frac >> (-s2_scale - 1)
            else:
                # Product too small, rounds to zero
                prod_fixed.next = 0

    @always_comb
    def compute_next_acc():
        if s2_en and not s2_is_zero:
            next_acc.next = acc_reg + prod_fixed
        else:
            next_acc.next = acc_reg

    @always_seq(clk.posedge, reset=rst)
    def stage3_reg():
        if s2_en:
            acc_reg.next   = next_acc
            valid_reg.next = True

    # ================================================================
    # Output: reinterpret signed 32-bit as unsigned for output port
    # ================================================================
    @always_comb
    def assemble_output():
        if acc_reg >= 0:
            acc.next = acc_reg
        else:
            acc.next = (1 << 32) + acc_reg

    @always_comb
    def drive_valid():
        valid.next = valid_reg

    return (decode_abs, decode_a, decode_b,
            stage1_reg, stage2_product, stage2_reg,
            compute_fixed, compute_next_acc, stage3_reg,
            assemble_output, drive_valid)


# ---- Verilog conversion ----

def convert():
    clk   = Signal(bool(0))
    rst   = ResetSignal(0, active=1, isasync=False)
    en    = Signal(bool(0))
    a     = Signal(intbv(0)[8:])
    b     = Signal(intbv(0)[8:])
    acc   = Signal(intbv(0)[32:])
    valid = Signal(bool(0))

    inst = mac_posit8(clk, rst, en, a, b, acc, valid)
    inst.convert(hdl='Verilog')
    print("Converted to Verilog: mac_posit8.v")


if __name__ == "__main__":
    convert()
