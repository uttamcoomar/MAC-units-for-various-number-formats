"""
MXFP8 Multiply-Accumulate Unit
================================

MXFP8 E4M3 operands with shared E8M0 block exponents, FP32 accumulator.

Per-element E4M3 encoding (8 bits):
  bit[7]     sign       (1 bit)
  bits[6:3]  exponent   (4 bits, bias 7)
  bits[2:0]  fraction   (3 bits, implicit leading 1 → 4-bit mantissa)

  Special values:
    exp=0, frac=0     : zero
    exp=0, frac!=0    : subnormal (flushed to zero in this design)
    exp=15, frac=7    : NaN (treated as zero)
    exp=1..14         : normal
    exp=15, frac=0..6 : normal (E4M3 has no infinities)

Shared E8M0 block exponent (8 bits, one per operand):
  8-bit unsigned biased exponent, bias 127.
  scale_factor = 2^(E8M0 - 127)
  E8M0 = 255 is NaN (treated as zero).

Effective value of element:
  value = E4M3_value × 2^(scale - 127)

Product exponent in FP32 (biased):
  fp32_exp = exp_a + exp_b + scale_a + scale_b - 141   (no norm shift)
           = exp_a + exp_b + scale_a + scale_b - 140   (with norm shift)

Pipeline (3 stages):
  Stage 1: Decode   – extract E4M3 fields, apply shared exponent
  Stage 2: Multiply – 4×4→8 mantissa product, compute FP32 exponent
  Stage 3: Accumulate – align, add/subtract, renormalize, latch

Accumulator: FP32 (1-8-23), same as FP16 and BF16 units.

Simplifications:
  - Subnormal E4M3 inputs flushed to zero (FTZ/DAZ)
  - NaN inputs (E4M3 0x7F/0xFF, E8M0 0xFF) treated as zero
  - Truncation rounding
"""

from myhdl import (
    block, Signal, intbv, always_seq, always_comb,
    ResetSignal, concat
)


@block
def mac_mxfp8(clk, rst, en, a, b, scale_a, scale_b, acc, valid):
    """
    Ports:
      clk, rst, en   – standard
      a       [8:]   – E4M3 operand A
      b       [8:]   – E4M3 operand B
      scale_a [8:]   – E8M0 shared block exponent for A
      scale_b [8:]   – E8M0 shared block exponent for B
      acc     [32:]  – FP32 accumulator output
      valid          – high when acc holds valid result
    """

    # ================================================================
    # Internal accumulator state (decomposed FP32)
    # ================================================================
    acc_s       = Signal(bool(0))
    acc_e       = Signal(intbv(0)[9:])
    acc_m       = Signal(intbv(0)[24:])
    acc_is_zero = Signal(bool(1))

    # ================================================================
    # Stage 1 registers: Decode
    # ================================================================
    s1_sign_a  = Signal(bool(0))
    s1_sign_b  = Signal(bool(0))
    s1_exp_a   = Signal(intbv(0)[4:])     # 4-bit E4M3 exponent
    s1_exp_b   = Signal(intbv(0)[4:])
    s1_mant_a  = Signal(intbv(0)[4:])     # 1 + 3 fraction bits
    s1_mant_b  = Signal(intbv(0)[4:])
    s1_scale_a = Signal(intbv(0)[8:])     # E8M0 shared exponent
    s1_scale_b = Signal(intbv(0)[8:])
    s1_zero    = Signal(bool(0))
    s1_en      = Signal(bool(0))

    # ================================================================
    # Stage 2 registers: Multiply result (FP32-formatted product)
    # ================================================================
    s2_prod_s    = Signal(bool(0))
    s2_prod_e    = Signal(intbv(0)[9:])
    s2_prod_m    = Signal(intbv(0)[24:])
    s2_is_zero   = Signal(bool(0))
    s2_en        = Signal(bool(0))

    # Stage 2 combinational
    raw_prod = Signal(intbv(0)[8:])        # 4×4 → 8 bits
    exp_sum  = Signal(intbv(0)[10:])       # up to 15+15+254+254 = 538

    # ================================================================
    # Stage 3 combinational signals (same as FP16/BF16)
    # ================================================================
    prod_bigger  = Signal(bool(0))
    exp_equal    = Signal(bool(0))
    exp_diff     = Signal(intbv(0)[9:])
    diff_gt_24   = Signal(bool(0))

    big_s        = Signal(bool(0))
    big_m        = Signal(intbv(0)[24:])
    small_s      = Signal(bool(0))
    small_m      = Signal(intbv(0)[24:])
    result_e     = Signal(intbv(0)[9:])
    same_sign    = Signal(bool(0))

    sum_m        = Signal(intbv(0)[25:])
    sum_overflow = Signal(bool(0))

    diff_m       = Signal(intbv(0)[24:])
    sub_sign     = Signal(bool(0))
    diff_is_zero = Signal(bool(0))

    lz_shift     = Signal(intbv(0)[5:])
    norm_m       = Signal(intbv(0)[24:])
    norm_e       = Signal(intbv(0)[9:])

    next_acc_s       = Signal(bool(0))
    next_acc_e       = Signal(intbv(0)[9:])
    next_acc_m       = Signal(intbv(0)[24:])
    next_acc_is_zero = Signal(bool(1))

    valid_reg = Signal(bool(0))

    # ================================================================
    # Stage 1: Decode E4M3 operands
    # ================================================================
    @always_seq(clk.posedge, reset=rst)
    def stage1_decode():
        if en:
            s1_sign_a.next  = a[7]
            s1_sign_b.next  = b[7]
            s1_exp_a.next   = a[7:3]      # bits [6:3] → 4-bit exponent
            s1_exp_b.next   = b[7:3]
            s1_scale_a.next = scale_a
            s1_scale_b.next = scale_b

            # Mantissa with implicit leading 1 (FTZ for denormals)
            # Also treat NaN (exp=15, frac=7) as zero
            if a[7:3] == 0:
                s1_mant_a.next = 0         # zero or denormal → FTZ
            elif a[7:3] == 15 and a[3:0] == 7:
                s1_mant_a.next = 0         # NaN → zero
            else:
                s1_mant_a.next = concat(intbv(1)[1:], a[3:0])

            if b[7:3] == 0:
                s1_mant_b.next = 0
            elif b[7:3] == 15 and b[3:0] == 7:
                s1_mant_b.next = 0
            else:
                s1_mant_b.next = concat(intbv(1)[1:], b[3:0])

            # Zero flag: either element is zero/denormal/NaN,
            # or either shared exponent is NaN (255)
            if a[7:3] == 0 or b[7:3] == 0:
                s1_zero.next = True
            elif a[7:3] == 15 and a[3:0] == 7:
                s1_zero.next = True
            elif b[7:3] == 15 and b[3:0] == 7:
                s1_zero.next = True
            elif scale_a == 255 or scale_b == 255:
                s1_zero.next = True
            else:
                s1_zero.next = False

            s1_en.next = True
        else:
            s1_en.next = False

    # ================================================================
    # Stage 2: Multiply → FP32-formatted product
    # ================================================================
    @always_comb
    def stage2_product():
        raw_prod.next = s1_mant_a * s1_mant_b

    @always_comb
    def stage2_exp_add():
        exp_sum.next = s1_exp_a + s1_exp_b + s1_scale_a + s1_scale_b

    @always_seq(clk.posedge, reset=rst)
    def stage2_multiply():
        if s1_en:
            s2_prod_s.next = s1_sign_a ^ s1_sign_b

            if s1_zero:
                s2_prod_e.next  = 0
                s2_prod_m.next  = 0
                s2_is_zero.next = True
            else:
                # Product FP32 exponent:
                #   fp32_exp = exp_a + exp_b + scale_a + scale_b - 141
                #   With norm shift (raw_prod[7]=1): subtract 140 instead
                #
                # Mantissa product: 4×4 → 8 bits (Q2.6)
                #   bit[7]=1: product ∈ [2.0, 3.52), shift right, exp+1
                #   bit[6]=1: product ∈ [1.0, 2.0), no shift
                if raw_prod[7]:
                    # Underflow check: exp_sum < 141
                    if exp_sum < 141:
                        s2_prod_e.next  = 0
                        s2_prod_m.next  = 0
                        s2_is_zero.next = True
                    else:
                        s2_prod_e.next  = exp_sum - 140
                        s2_prod_m.next  = concat(intbv(1)[1:],
                                                 raw_prod[7:0],
                                                 intbv(0)[16:])
                        s2_is_zero.next = False
                else:
                    if exp_sum < 142:
                        s2_prod_e.next  = 0
                        s2_prod_m.next  = 0
                        s2_is_zero.next = True
                    else:
                        s2_prod_e.next  = exp_sum - 141
                        s2_prod_m.next  = concat(intbv(1)[1:],
                                                 raw_prod[6:0],
                                                 intbv(0)[17:])
                        s2_is_zero.next = False

            s2_en.next = True
        else:
            s2_en.next = False

    # ================================================================
    # Stage 3: Accumulate (identical to FP16/BF16)
    # ================================================================

    @always_comb
    def cmp_exp():
        if s2_prod_e > acc_e:
            prod_bigger.next = True
            exp_equal.next   = False
            exp_diff.next    = s2_prod_e - acc_e
            diff_gt_24.next  = ((s2_prod_e - acc_e) > 24)
        elif acc_e > s2_prod_e:
            prod_bigger.next = False
            exp_equal.next   = False
            exp_diff.next    = acc_e - s2_prod_e
            diff_gt_24.next  = ((acc_e - s2_prod_e) > 24)
        else:
            prod_bigger.next = False
            exp_equal.next   = True
            exp_diff.next    = 0
            diff_gt_24.next  = False

    @always_comb
    def align():
        if prod_bigger:
            big_s.next    = s2_prod_s
            big_m.next    = s2_prod_m
            small_s.next  = acc_s
            small_m.next  = acc_m >> exp_diff
            result_e.next = s2_prod_e
        elif exp_equal:
            if s2_prod_m >= acc_m:
                big_s.next    = s2_prod_s
                big_m.next    = s2_prod_m
                small_s.next  = acc_s
                small_m.next  = acc_m
            else:
                big_s.next    = acc_s
                big_m.next    = acc_m
                small_s.next  = s2_prod_s
                small_m.next  = s2_prod_m
            result_e.next = s2_prod_e
        else:
            big_s.next    = acc_s
            big_m.next    = acc_m
            small_s.next  = s2_prod_s
            small_m.next  = s2_prod_m >> exp_diff
            result_e.next = acc_e

        same_sign.next = (s2_prod_s == acc_s)

    @always_comb
    def add_path():
        sum_m.next        = big_m + small_m
        sum_overflow.next = ((big_m + small_m) >= (1 << 24))

    @always_comb
    def sub_path():
        diff_m.next       = big_m - small_m
        sub_sign.next     = big_s
        diff_is_zero.next = (big_m == small_m)

    @always_comb
    def leading_one():
        if diff_m[23]:
            lz_shift.next = 0
            norm_m.next   = diff_m
        elif diff_m[22]:
            lz_shift.next = 1
            norm_m.next   = diff_m << 1
        elif diff_m[21]:
            lz_shift.next = 2
            norm_m.next   = diff_m << 2
        elif diff_m[20]:
            lz_shift.next = 3
            norm_m.next   = diff_m << 3
        elif diff_m[19]:
            lz_shift.next = 4
            norm_m.next   = diff_m << 4
        elif diff_m[18]:
            lz_shift.next = 5
            norm_m.next   = diff_m << 5
        elif diff_m[17]:
            lz_shift.next = 6
            norm_m.next   = diff_m << 6
        elif diff_m[16]:
            lz_shift.next = 7
            norm_m.next   = diff_m << 7
        elif diff_m[15]:
            lz_shift.next = 8
            norm_m.next   = diff_m << 8
        elif diff_m[14]:
            lz_shift.next = 9
            norm_m.next   = diff_m << 9
        elif diff_m[13]:
            lz_shift.next = 10
            norm_m.next   = diff_m << 10
        elif diff_m[12]:
            lz_shift.next = 11
            norm_m.next   = diff_m << 11
        elif diff_m[11]:
            lz_shift.next = 12
            norm_m.next   = diff_m << 12
        elif diff_m[10]:
            lz_shift.next = 13
            norm_m.next   = diff_m << 13
        else:
            lz_shift.next = 0
            norm_m.next   = 0

    @always_comb
    def norm_exp():
        if lz_shift > result_e:
            norm_e.next = 0
        else:
            norm_e.next = result_e - lz_shift

    @always_comb
    def acc_mux():
        next_acc_s.next       = acc_s
        next_acc_e.next       = acc_e
        next_acc_m.next       = acc_m
        next_acc_is_zero.next = acc_is_zero

        if s2_en:
            if s2_is_zero:
                pass

            elif acc_is_zero:
                next_acc_s.next       = s2_prod_s
                next_acc_e.next       = s2_prod_e
                next_acc_m.next       = s2_prod_m
                next_acc_is_zero.next = False

            elif diff_gt_24:
                if prod_bigger:
                    next_acc_s.next       = s2_prod_s
                    next_acc_e.next       = s2_prod_e
                    next_acc_m.next       = s2_prod_m
                    next_acc_is_zero.next = False

            elif same_sign:
                if sum_overflow:
                    next_acc_m.next = sum_m[25:1]
                    next_acc_e.next = result_e + 1
                else:
                    next_acc_m.next = sum_m[24:]
                    next_acc_e.next = result_e
                next_acc_s.next       = big_s
                next_acc_is_zero.next = False

            else:
                if diff_is_zero:
                    next_acc_s.next       = False
                    next_acc_e.next       = 0
                    next_acc_m.next       = 0
                    next_acc_is_zero.next = True
                elif norm_m == 0:
                    next_acc_s.next       = False
                    next_acc_e.next       = 0
                    next_acc_m.next       = 0
                    next_acc_is_zero.next = True
                else:
                    next_acc_s.next       = sub_sign
                    next_acc_e.next       = norm_e
                    next_acc_m.next       = norm_m
                    next_acc_is_zero.next = False

    # ================================================================
    # Stage 3: Latch
    # ================================================================
    @always_seq(clk.posedge, reset=rst)
    def stage3_reg():
        if s2_en:
            acc_s.next       = next_acc_s
            acc_e.next       = next_acc_e
            acc_m.next       = next_acc_m
            acc_is_zero.next = next_acc_is_zero
            valid_reg.next   = True

    # ================================================================
    # Output
    # ================================================================
    @always_comb
    def assemble_output():
        if acc_is_zero:
            acc.next = 0
        else:
            acc.next = concat(acc_s, acc_e[8:0], acc_m[23:0])

    @always_comb
    def drive_valid():
        valid.next = valid_reg

    return (stage1_decode, stage2_product, stage2_exp_add,
            stage2_multiply,
            cmp_exp, align, add_path, sub_path, leading_one, norm_exp,
            acc_mux, stage3_reg, assemble_output, drive_valid)


# ---- Verilog conversion ----

def convert():
    clk     = Signal(bool(0))
    rst     = ResetSignal(0, active=1, isasync=False)
    en      = Signal(bool(0))
    a       = Signal(intbv(0)[8:])
    b       = Signal(intbv(0)[8:])
    scale_a = Signal(intbv(0)[8:])
    scale_b = Signal(intbv(0)[8:])
    acc     = Signal(intbv(0)[32:])
    valid   = Signal(bool(0))

    inst = mac_mxfp8(clk, rst, en, a, b, scale_a, scale_b, acc, valid)
    inst.convert(hdl='Verilog')
    print("Converted to Verilog: mac_mxfp8.v")


if __name__ == "__main__":
    convert()
