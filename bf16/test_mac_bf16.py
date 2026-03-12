"""
BF16 MAC Unit — Testbench
=========================

Golden model uses Python's `struct` module for bit-exact IEEE 754
conversions.  BF16 is the upper 16 bits of an FP32 value (truncated).

Tests cover:
  1. Reset clears accumulator to +0.0
  2. Single MAC: 1.5 × 2.0 = 3.0
  3. Two MACs: accumulate 1.5×2.0 + 0.5×4.0 = 5.0
  4. Negative operands: (-1.5) × 2.0 = -3.0
  5. Mixed sign accumulation: 3.0 + (-3.0) = 0.0
  6. Random 50-pair sequence vs golden model
  7. Mid-sequence reset
  8. Enable gating
"""

import struct
import random
from myhdl import (
    block, Signal, intbv, ResetSignal,
    delay, instance, StopSimulation
)
from mac_bf16 import mac_bf16


# ================================================================
# IEEE 754 helper functions
# ================================================================

def float_to_bf16(f):
    """Convert Python float → 16-bit BF16 integer (bit pattern).

    BF16 is simply the upper 16 bits of the FP32 representation,
    truncated (no rounding).
    """
    packed = struct.pack('>f', f)
    fp32_bits = struct.unpack('>I', packed)[0]
    return (fp32_bits >> 16) & 0xFFFF


def bf16_to_float(bits):
    """Convert 16-bit BF16 integer (bit pattern) → Python float.

    Reconstruct FP32 by placing the 16-bit value in the upper half
    and zeroing the lower 16 bits.
    """
    fp32_bits = (bits & 0xFFFF) << 16
    packed = struct.pack('>I', fp32_bits)
    return struct.unpack('>f', packed)[0]


def float_to_fp32(f):
    """Convert Python float → 32-bit FP32 integer (bit pattern)."""
    packed = struct.pack('>f', f)
    return struct.unpack('>I', packed)[0]


def fp32_to_float(bits):
    """Convert 32-bit FP32 integer (bit pattern) → Python float."""
    packed = struct.pack('>I', bits & 0xFFFFFFFF)
    return struct.unpack('>f', packed)[0]


def bf16_mac_golden(pairs):
    """
    Golden model: accumulate a×b products using FP32 arithmetic.

    Each pair is (float_a, float_b).  Inputs are first quantised to
    BF16 (round-trip through bit pattern) then multiplied and
    accumulated in FP32.  Returns the final accumulator value as a
    Python float.
    """
    acc = 0.0
    results = []
    for a_f, b_f in pairs:
        a_q = bf16_to_float(float_to_bf16(a_f))
        b_q = bf16_to_float(float_to_bf16(b_f))
        prod = float(a_q) * float(b_q)
        acc = float(acc) + prod
        results.append(acc)
    return results


def generate_bf16_pairs(n, seed=42):
    """
    Generate n random (float_a, float_b) pairs in BF16 range.

    Uses modest magnitudes to avoid overflow in 50-element accumulation.
    Range: [-4.0, 4.0]
    """
    rng = random.Random(seed)
    pairs = []
    for _ in range(n):
        a = rng.uniform(-4.0, 4.0)
        b = rng.uniform(-4.0, 4.0)
        pairs.append((a, b))
    return pairs


# ================================================================
# Simulation utilities
# ================================================================

CLK_HALF = 5  # 10 ns period → 100 MHz

@block
def tb_bf16():
    clk = Signal(bool(0))
    rst = ResetSignal(0, active=1, isasync=False)
    en  = Signal(bool(0))
    a   = Signal(intbv(0)[16:])
    b   = Signal(intbv(0)[16:])
    acc = Signal(intbv(0)[32:])
    valid = Signal(bool(0))

    dut = mac_bf16(clk, rst, en, a, b, acc, valid)

    @instance
    def clkgen():
        while True:
            clk.next = not clk
            yield delay(CLK_HALF)

    def tick(n=1):
        for _ in range(n):
            yield clk.posedge

    @instance
    def stimulus():
        PIPELINE_LATENCY = 3  # decode + multiply + accumulate

        def do_reset():
            rst.next = 1
            en.next = 0
            a.next = 0
            b.next = 0
            yield from tick(2)
            rst.next = 0
            yield from tick(1)

        def feed(fa, fb):
            a.next = float_to_bf16(fa)
            b.next = float_to_bf16(fb)
            en.next = 1
            yield from tick(1)
            en.next = 0

        def flush():
            yield from tick(PIPELINE_LATENCY + 1)

        def check_acc_float(expected_float, label, tol_rel=1e-3):
            raw = int(acc)
            if expected_float == 0.0:
                if raw == 0 or raw == 0x80000000:
                    print(f"  PASS {label}: acc = 0.0 (expected 0.0)")
                    return True
                else:
                    actual = fp32_to_float(raw)
                    if abs(actual) < 1e-6:
                        print(f"  PASS {label}: acc = {actual} ≈ 0.0")
                        return True
                    print(f"  FAIL {label}: acc = 0x{raw:08X} ({actual}), "
                          f"expected 0.0")
                    return False
            else:
                actual = fp32_to_float(raw)
                rel_err = abs(actual - expected_float) / abs(expected_float)
                if rel_err < tol_rel:
                    print(f"  PASS {label}: acc = {actual} "
                          f"(expected {expected_float}, err={rel_err:.2e})")
                    return True
                else:
                    print(f"  FAIL {label}: acc = {actual} "
                          f"(expected {expected_float}, err={rel_err:.2e})")
                    return False

        all_pass = True

        # ==== Test 1: Reset ====
        print("Test 1: Reset")
        yield from do_reset()
        raw = int(acc)
        if raw == 0:
            print("  PASS: acc = 0x00000000 after reset")
        else:
            print(f"  FAIL: acc = 0x{raw:08X} after reset")
            all_pass = False

        # ==== Test 2: Single MAC — 1.5 × 2.0 = 3.0 ====
        print("Test 2: Single MAC 1.5 × 2.0 = 3.0")
        yield from do_reset()
        yield from feed(1.5, 2.0)
        yield from flush()
        if not check_acc_float(3.0, "1.5×2.0"):
            all_pass = False

        # ==== Test 3: Two MACs — 1.5×2.0 + 0.5×4.0 = 5.0 ====
        print("Test 3: Two MACs = 5.0")
        yield from do_reset()
        yield from feed(1.5, 2.0)
        yield from feed(0.5, 4.0)
        yield from flush()
        if not check_acc_float(5.0, "1.5×2.0 + 0.5×4.0"):
            all_pass = False

        # ==== Test 4: Negative operand — (-1.5) × 2.0 = -3.0 ====
        print("Test 4: Negative operand (-1.5) × 2.0 = -3.0")
        yield from do_reset()
        yield from feed(-1.5, 2.0)
        yield from flush()
        if not check_acc_float(-3.0, "(-1.5)×2.0"):
            all_pass = False

        # ==== Test 5: Cancellation — 1.5×2.0 + (-1.5)×2.0 = 0.0 ====
        print("Test 5: Cancellation to zero")
        yield from do_reset()
        yield from feed(1.5, 2.0)
        yield from feed(-1.5, 2.0)
        yield from flush()
        if not check_acc_float(0.0, "3.0 + (-3.0)"):
            all_pass = False

        # ==== Test 6: Random 50-pair sequence ====
        print("Test 6: Random 50-pair sequence")
        yield from do_reset()
        pairs = generate_bf16_pairs(50, seed=42)
        golden = bf16_mac_golden(pairs)

        for fa, fb in pairs:
            yield from feed(fa, fb)
        yield from flush()

        expected = golden[-1]
        if not check_acc_float(expected, "50-pair acc", tol_rel=5e-3):
            all_pass = False

        # ==== Test 7: Mid-sequence reset ====
        print("Test 7: Mid-sequence reset")
        yield from do_reset()
        yield from feed(1.0, 1.0)
        yield from flush()
        if not check_acc_float(1.0, "before reset"):
            all_pass = False

        yield from do_reset()
        raw = int(acc)
        if raw == 0:
            print("  PASS: acc = 0 after mid-sequence reset")
        else:
            print(f"  FAIL: acc = 0x{raw:08X} after mid-sequence reset")
            all_pass = False

        yield from feed(2.0, 3.0)
        yield from flush()
        if not check_acc_float(6.0, "after reset, 2.0×3.0"):
            all_pass = False

        # ==== Test 8: Enable gating ====
        print("Test 8: Enable gating")
        yield from do_reset()
        yield from feed(1.0, 1.0)
        yield from flush()
        if not check_acc_float(1.0, "acc=1.0"):
            all_pass = False

        a.next = float_to_bf16(100.0)
        b.next = float_to_bf16(100.0)
        en.next = 0
        yield from tick(5)
        if not check_acc_float(1.0, "acc still 1.0 (en=0)"):
            all_pass = False

        # ==== Summary ====
        print()
        if all_pass:
            print("ALL TESTS PASSED")
        else:
            print("SOME TESTS FAILED")

        raise StopSimulation

    return dut, clkgen, stimulus


# ---- Run ----
if __name__ == "__main__":
    tb = tb_bf16()
    tb.config_sim(trace=True)
    tb.run_sim()
