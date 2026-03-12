"""
LNS8 Multiply-Accumulate Unit
===============================

8-bit Logarithmic Number System operands, 16-bit LNS accumulator.

LNS8 encoding (8 bits):
  bit[7]     sign  (0 = positive, 1 = negative)
  bits[6:0]  biased log magnitude  (0 = zero, 1..127 = valid)
             log2(|x|) = (L - 64) / 16    [Q3.4, bias=64]
             |x| range: 2^(-3.9375) ≈ 0.065  to  2^(3.9375) ≈ 15.35

LNS16 accumulator (16 bits, output format):
  bit[15]    sign
  bits[14:0] biased log magnitude  (0 = zero, 1..32767 = valid)
             log2(|x|) = (L - 8192) / 256  [Q7.8, bias=8192]

Three-stage pipeline:
  Stage 1: Decode   – extract sign and log field, detect zero
  Stage 2: Multiply – ADD log fields (this is the cheap stage!)
  Stage 3: Accumulate – log-domain addition via Gaussian logarithm LUTs

Log-domain addition:
  To compute z = x + y in LNS (both non-zero, |x| >= |y|):
    Let delta = log|x| - log|y| >= 0
    Same sign:   log|z| = log|x| + f(delta)   where f(d) = log2(1 + 2^(-d))
    Diff sign:   log|z| = log|x| + g(delta)   where g(d) = log2(|1 - 2^(-d)|)
  f() and g() are the Gaussian logarithm functions, stored as 128-entry LUTs.

LUT parameters:
  - 128 entries each, indexed by (delta >> 4), capped at 127
  - Each entry covers 16 acc-LSBs = 1/16 octave
  - Effective range: ~8 octaves (2^8 = 256:1 dynamic range)
  - Beyond 8 octaves, corrections are < 1 LSB (negligible)

Simplifications:
  - Near-cancellation (diff sign, delta < 16 acc-units) flushes to zero
  - No overflow/underflow handling beyond clamping
  - Truncation rounding on LUT index
"""

import math
from myhdl import (
    block, Signal, intbv, always_seq, always_comb,
    ResetSignal, concat
)

# ================================================================
# LNS format constants
# ================================================================
LNS8_BIAS  = 64     # Bias for 7-bit input log field
LNS8_RES   = 16     # Input resolution: LSBs per octave (Q3.4)
LNS16_BIAS = 8192   # Bias for 15-bit accumulator log field
LNS16_RES  = 256    # Accumulator resolution: LSBs per octave (Q7.8)
SCALE_UP   = LNS16_RES // LNS8_RES  # = 16 (multiply to convert)

# ================================================================
# Gaussian logarithm LUTs (computed at import time)
# ================================================================
LUT_SIZE  = 128   # entries
LUT_SHIFT = 4     # index = delta >> LUT_SHIFT

def _make_f_lut():
    """Same-sign addition: f(delta) = log2(1 + 2^(-delta)) * LNS16_RES

    delta is in accumulator LSB units; index i covers delta in
    [i*16, (i+1)*16) with representative value at i*16.
    """
    lut = []
    for i in range(LUT_SIZE):
        delta_oct = i * (1 << LUT_SHIFT) / LNS16_RES
        val = math.log2(1.0 + 2.0**(-delta_oct)) * LNS16_RES
        lut.append(int(round(val)))
    return tuple(lut)

def _make_g_lut():
    """Diff-sign subtraction: g(delta) = log2(|1 - 2^(-delta)|) * LNS16_RES

    For index 0 (delta near zero): use sentinel -16384 to force
    the result below minimum biased log, triggering flush-to-zero.
    """
    lut = []
    for i in range(LUT_SIZE):
        if i == 0:
            lut.append(-16384)  # sentinel: near-cancellation
        else:
            delta_oct = i * (1 << LUT_SHIFT) / LNS16_RES
            val = math.log2(abs(1.0 - 2.0**(-delta_oct))) * LNS16_RES
            lut.append(int(round(val)))
    return tuple(lut)

F_ROM = _make_f_lut()
G_ROM = _make_g_lut()


@block
def mac_lns8(clk, rst, en, a, b, acc, valid):

    # ================================================================
    # Internal accumulator state (decomposed LNS16)
    # ================================================================
    acc_sign    = Signal(bool(0))
    acc_log     = Signal(intbv(0)[15:])   # biased, 0 = zero
    acc_is_zero = Signal(bool(1))

    # ================================================================
    # Stage 1 registers: Decode
    # ================================================================
    s1_sign_a = Signal(bool(0))
    s1_sign_b = Signal(bool(0))
    s1_log_a  = Signal(intbv(0)[7:])      # 7-bit biased log
    s1_log_b  = Signal(intbv(0)[7:])
    s1_zero   = Signal(bool(0))
    s1_en     = Signal(bool(0))

    # ================================================================
    # Stage 2 registers: Multiply (log-domain addition)
    # ================================================================
    s2_sign    = Signal(bool(0))
    s2_log     = Signal(intbv(0)[15:])    # biased in LNS16 format
    s2_is_zero = Signal(bool(0))
    s2_en      = Signal(bool(0))

    # Stage 2 combinational
    raw_log_sum = Signal(intbv(0)[8:])     # L_a + L_b, max 254

    # ================================================================
    # Stage 3 combinational signals
    # ================================================================
    prod_bigger = Signal(bool(0))
    same_sign   = Signal(bool(0))
    bigger_log  = Signal(intbv(0)[15:])
    delta       = Signal(intbv(0)[15:])

    lut_idx     = Signal(intbv(0, min=0, max=LUT_SIZE))
    f_val       = Signal(intbv(0, min=0, max=512))
    g_val       = Signal(intbv(0, min=-16384, max=512))

    # Next accumulator state
    next_sign    = Signal(bool(0))
    next_log     = Signal(intbv(0)[15:])
    next_is_zero = Signal(bool(1))

    valid_reg = Signal(bool(0))

    # ================================================================
    # Stage 1: Decode LNS8 operands (trivial for LNS!)
    # ================================================================
    @always_seq(clk.posedge, reset=rst)
    def stage1_decode():
        if en:
            s1_sign_a.next = a[7]
            s1_sign_b.next = b[7]
            s1_log_a.next  = a[7:0]       # bits [6:0]
            s1_log_b.next  = b[7:0]

            # Zero if either log field is 0
            if a[7:0] == 0 or b[7:0] == 0:
                s1_zero.next = True
            else:
                s1_zero.next = False

            s1_en.next = True
        else:
            s1_en.next = False

    # ================================================================
    # Stage 2: Multiply = ADD logs + XOR signs
    # ================================================================
    @always_comb
    def stage2_add_logs():
        raw_log_sum.next = s1_log_a + s1_log_b

    @always_seq(clk.posedge, reset=rst)
    def stage2_reg():
        if s1_en:
            s2_sign.next = s1_sign_a ^ s1_sign_b

            if s1_zero:
                s2_log.next     = 0
                s2_is_zero.next = True
            else:
                # Convert product log to LNS16 biased format:
                # log2(|a*b|) = (L_a-64)/16 + (L_b-64)/16
                # In LNS16 units:
                #   biased = ((L_a-64) + (L_b-64)) * 16 + 8192
                #          = (L_a + L_b - 128) * 16 + 8192
                #          = (L_a + L_b) * 16 - 2048 + 8192
                #          = raw_log_sum * 16 + 6144
                s2_log.next     = (raw_log_sum << 4) + 6144
                s2_is_zero.next = False

            s2_en.next = True
        else:
            s2_en.next = False

    # ================================================================
    # Stage 3: Accumulate — log-domain addition via LUT
    # ================================================================

    # Step A: Compare magnitudes (log values) and compute delta
    @always_comb
    def compare():
        same_sign.next   = (s2_sign == acc_sign)

        if s2_log > acc_log:
            prod_bigger.next = True
            bigger_log.next  = s2_log
            delta.next       = s2_log - acc_log
        elif acc_log > s2_log:
            prod_bigger.next = False
            bigger_log.next  = acc_log
            delta.next       = acc_log - s2_log
        else:
            prod_bigger.next = False
            bigger_log.next  = acc_log
            delta.next       = 0

    # Step B: Compute LUT index (delta >> 4, capped at 127)
    @always_comb
    def index_compute():
        if delta >= (LUT_SIZE << LUT_SHIFT):
            lut_idx.next = LUT_SIZE - 1
        else:
            lut_idx.next = delta[11:4]    # bits [10:4] = 7 bits

    # Step C: LUT lookups (separate blocks so they read settled lut_idx)
    @always_comb
    def f_lookup():
        f_val.next = F_ROM[lut_idx]

    @always_comb
    def g_lookup():
        g_val.next = G_ROM[lut_idx]

    # Step D: Compute next accumulator state
    @always_comb
    def acc_mux():
        next_sign.next    = acc_sign
        next_log.next     = acc_log
        next_is_zero.next = acc_is_zero

        if s2_en:
            if s2_is_zero:
                pass  # product is zero, no change

            elif acc_is_zero:
                # Load product directly
                next_sign.next    = s2_sign
                next_log.next     = s2_log
                next_is_zero.next = False

            elif same_sign:
                # Same sign: result_log = bigger_log + f(delta)
                next_sign.next    = acc_sign
                next_log.next     = bigger_log + f_val
                next_is_zero.next = False

            else:
                # Different signs: subtraction
                if delta == 0:
                    # Exact cancellation
                    next_sign.next    = False
                    next_log.next     = 0
                    next_is_zero.next = True
                else:
                    # result_log = bigger_log + g(delta)
                    # g is negative; check for underflow
                    if (bigger_log + g_val) < 1:
                        # Result too small, flush to zero
                        next_sign.next    = False
                        next_log.next     = 0
                        next_is_zero.next = True
                    else:
                        if prod_bigger:
                            next_sign.next = s2_sign
                        else:
                            next_sign.next = acc_sign
                        next_log.next     = bigger_log + g_val
                        next_is_zero.next = False

    # ================================================================
    # Stage 3: Latch
    # ================================================================
    @always_seq(clk.posedge, reset=rst)
    def stage3_reg():
        if s2_en:
            acc_sign.next    = next_sign
            acc_log.next     = next_log
            acc_is_zero.next = next_is_zero
            valid_reg.next   = True

    # ================================================================
    # Output: assemble LNS16 bit pattern
    # ================================================================
    @always_comb
    def assemble_output():
        if acc_is_zero:
            acc.next = 0
        else:
            acc.next = concat(acc_sign, acc_log)

    @always_comb
    def drive_valid():
        valid.next = valid_reg

    return (stage1_decode, stage2_add_logs, stage2_reg,
            compare, index_compute, f_lookup, g_lookup, acc_mux,
            stage3_reg, assemble_output, drive_valid)


# ---- Verilog conversion ----

def convert():
    clk   = Signal(bool(0))
    rst   = ResetSignal(0, active=1, isasync=False)
    en    = Signal(bool(0))
    a     = Signal(intbv(0)[8:])
    b     = Signal(intbv(0)[8:])
    acc   = Signal(intbv(0)[16:])
    valid = Signal(bool(0))

    inst = mac_lns8(clk, rst, en, a, b, acc, valid)
    inst.convert(hdl='Verilog')
    print("Converted to Verilog: mac_lns8.v")


if __name__ == "__main__":
    convert()
