"""
FP16 Multiply-Accumulate Unit
==============================

IEEE 754 half-precision operands (1-5-10), FP32 accumulator (1-8-23).
Three-stage pipeline:
  Stage 1: Decode   — extract sign/exp/frac, prepend implicit 1, detect zero
  Stage 2: Multiply — mantissa product, compute FP32 exponent, normalize
  Stage 3: Accumulate — align, add/subtract, renormalize, latch

Latency: 3 clock cycles from (a, b) input to updated accumulator.

Simplifications:
  - Denormal inputs flushed to zero (FTZ/DAZ)
  - NaN/Inf not handled
  - Truncation rounding

NOTE: All combinational intermediates are declared as Signals (not local
Python variables) so that MyHDL's Verilog converter can handle them.
"""

from myhdl import (
    block, Signal, intbv, always_seq, always_comb,
    ResetSignal, concat
)


@block
def mac_fp16(clk, rst, en, a, b, acc, valid):

    # ================================================================
    # Internal accumulator state (decomposed FP32)
    # ================================================================
    acc_s       = Signal(bool(0))
    acc_e       = Signal(intbv(0)[9:])     # 9 bits to avoid overflow
    acc_m       = Signal(intbv(0)[24:])
    acc_is_zero = Signal(bool(1))

    # ================================================================
    # Stage 1 registers: Decode
    # ================================================================
    s1_sign_a = Signal(bool(0))
    s1_sign_b = Signal(bool(0))
    s1_exp_a  = Signal(intbv(0)[5:])
    s1_exp_b  = Signal(intbv(0)[5:])
    s1_mant_a = Signal(intbv(0)[11:])
    s1_mant_b = Signal(intbv(0)[11:])
    s1_zero   = Signal(bool(0))
    s1_en     = Signal(bool(0))

    # ================================================================
    # Stage 2 registers: Multiply result (FP32-formatted product)
    # ================================================================
    s2_prod_s    = Signal(bool(0))
    s2_prod_e    = Signal(intbv(0)[9:])
    s2_prod_m    = Signal(intbv(0)[24:])
    s2_is_zero   = Signal(bool(0))
    s2_en        = Signal(bool(0))

    # Stage 2 combinational: raw mantissa product
    raw_prod = Signal(intbv(0)[22:])

    # ================================================================
    # Stage 3 combinational signals for accumulation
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

    # Add path
    sum_m        = Signal(intbv(0)[25:])
    sum_overflow = Signal(bool(0))

    # Subtract path
    diff_m       = Signal(intbv(0)[24:])
    sub_sign     = Signal(bool(0))
    diff_is_zero = Signal(bool(0))

    # Leading-one renormalization
    lz_shift     = Signal(intbv(0)[5:])
    norm_m       = Signal(intbv(0)[24:])
    norm_e       = Signal(intbv(0)[9:])

    # Final next-state
    next_acc_s       = Signal(bool(0))
    next_acc_e       = Signal(intbv(0)[9:])
    next_acc_m       = Signal(intbv(0)[24:])
    next_acc_is_zero = Signal(bool(1))

    valid_reg = Signal(bool(0))

    # ================================================================
    # Stage 1: Decode FP16 operands
    # ================================================================
    @always_seq(clk.posedge, reset=rst)
    def stage1_decode():
        if en:
            s1_sign_a.next = a[15]
            s1_sign_b.next = b[15]
            s1_exp_a.next = a[15:10]
            s1_exp_b.next = b[15:10]

            if a[15:10] == 0:
                s1_mant_a.next = 0
            else:
                s1_mant_a.next = concat(intbv(1)[1:], a[10:0])

            if b[15:10] == 0:
                s1_mant_b.next = 0
            else:
                s1_mant_b.next = concat(intbv(1)[1:], b[10:0])

            if a[15:10] == 0 or b[15:10] == 0:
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

    @always_seq(clk.posedge, reset=rst)
    def stage2_multiply():
        if s1_en:
            s2_prod_s.next = s1_sign_a ^ s1_sign_b

            if s1_zero:
                s2_prod_e.next = 0
                s2_prod_m.next = 0
                s2_is_zero.next = True
            else:
                if raw_prod[21]:
                    s2_prod_e.next = s1_exp_a + s1_exp_b + 98
                    s2_prod_m.next = concat(intbv(1)[1:],
                                            raw_prod[21:0],
                                            intbv(0)[2:])
                else:
                    s2_prod_e.next = s1_exp_a + s1_exp_b + 97
                    s2_prod_m.next = concat(intbv(1)[1:],
                                            raw_prod[20:0],
                                            intbv(0)[3:])
                s2_is_zero.next = False

            s2_en.next = True
        else:
            s2_en.next = False

    # ================================================================
    # Stage 3: Accumulate — combinational datapath
    # ================================================================

    # Step A: Compare exponents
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

    # Step B: Align mantissas
    @always_comb
    def align():
        if prod_bigger:
            big_s.next    = s2_prod_s
            big_m.next    = s2_prod_m
            small_s.next  = acc_s
            small_m.next  = acc_m >> exp_diff
            result_e.next = s2_prod_e
        elif exp_equal:
            # Equal exponents: put larger mantissa as "big"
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

    # Step C: Add path
    @always_comb
    def add_path():
        sum_m.next        = big_m + small_m
        sum_overflow.next = ((big_m + small_m) >= (1 << 24))

    # Step D: Subtract path (big - small, since big_m >= small_m)
    @always_comb
    def sub_path():
        diff_m.next      = big_m - small_m
        sub_sign.next    = big_s
        diff_is_zero.next = (big_m == small_m)

    # Step E: Leading-one detection for renormalization
    # Split into two blocks so that norm_e reads the settled lz_shift.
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

    # Step F: Mux into next accumulator state
    @always_comb
    def acc_mux():
        next_acc_s.next       = acc_s
        next_acc_e.next       = acc_e
        next_acc_m.next       = acc_m
        next_acc_is_zero.next = acc_is_zero

        if s2_en:
            if s2_is_zero:
                pass  # product zero — no change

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
                # else: acc unchanged (product shifted away)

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
                # Subtract path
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
    # Output: assemble FP32 bit pattern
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

    return (stage1_decode, stage2_product, stage2_multiply,
            cmp_exp, align, add_path, sub_path, leading_one, norm_exp,
            acc_mux, stage3_reg, assemble_output, drive_valid)


# ---- Verilog conversion ----

def convert():
    clk   = Signal(bool(0))
    rst   = ResetSignal(0, active=1, isasync=False)
    en    = Signal(bool(0))
    a     = Signal(intbv(0)[16:])
    b     = Signal(intbv(0)[16:])
    acc   = Signal(intbv(0)[32:])
    valid = Signal(bool(0))

    inst = mac_fp16(clk, rst, en, a, b, acc, valid)
    inst.convert(hdl='Verilog')
    print("Converted to Verilog: mac_fp16.v")


if __name__ == "__main__":
    convert()
