#!/usr/bin/env python3
# test_mac_mxfp8.py
# Send MXFP8 (E4M3 + E8M0 block scale) pairs to FPGA MAC and verify
# Protocol: send a, b, scale_a, scale_b  (4 bytes)
#           receive acc (4 bytes, float32)
# Usage: python3 test_mac_mxfp8.py

import serial
import struct
import time

PORT     = '/dev/ttyUSB0'
BAUDRATE = 115200

# --------------------------------------------------------
# E4M3 encoder/decoder (MXFP8 element format)
# Format: 1 sign + 4 exponent + 3 mantissa, bias=7
# NaN = S=0, E=1111, M=111 (0x7F) — treated as zero
# --------------------------------------------------------
def e4m3_to_float(bits):
    bits = bits & 0xFF
    sign  = -1 if (bits & 0x80) else 1
    exp   = (bits >> 3) & 0x0F
    mant  = bits & 0x07

    if exp == 0 and mant == 0:
        return 0.0
    if exp == 15 and mant == 7:
        return float('nan')   # NaN

    if exp == 0:
        # subnormal
        value = sign * (mant / 8.0) * (2.0 ** (-6))
    else:
        value = sign * (1.0 + mant / 8.0) * (2.0 ** (exp - 7))
    return value

def float_to_e4m3(f):
    """Find closest E4M3 encoding"""
    best = min(range(256), key=lambda b: abs(e4m3_to_float(b) - f)
               if not (b == 0x7F or b == 0xFF) else float('inf'))
    return best

# --------------------------------------------------------
# E8M0 encoder (block scale exponent, bias=127)
# Encodes powers of 2: value = 2^(bits - 127)
# --------------------------------------------------------
def scale_to_e8m0(power_of_2):
    """Encode a power of 2 as E8M0 byte: e.g. 0 → 127, 1 → 128, -1 → 126"""
    val = power_of_2 + 127
    return max(0, min(254, val))   # 255 is reserved (NaN)

def e8m0_to_float(bits):
    if bits == 255: return float('nan')
    return 2.0 ** (bits - 127)

def bytes_to_float32(b):
    return struct.unpack('>f', b)[0]

def send_mac(port, a_bits, b_bits, sa_bits, sb_bits):
    port.reset_input_buffer()
    payload = bytes([a_bits & 0xFF, b_bits & 0xFF,
                     sa_bits & 0xFF, sb_bits & 0xFF])
    start = time.perf_counter()
    port.write(payload)
    response = port.read(4)
    end = time.perf_counter()
    if len(response) != 4:
        print(f"  ERROR: Expected 4 bytes, got {len(response)}")
        return None, None
    return bytes_to_float32(response), (end - start) * 1e6

def reset_accumulator(port):
    port.reset_input_buffer()
    port.write(b'R')
    time.sleep(0.5)
    port.reset_input_buffer()

def main():
    print(f"Connecting to {PORT} at {BAUDRATE} baud...")
    port = serial.Serial(PORT, baudrate=BAUDRATE, timeout=2.0)
    time.sleep(0.2)

    print("\nE4M3 encoding of test values:")
    for v in [1.0, 2.0, 0.5, -1.0, 1.5]:
        b = float_to_e4m3(v)
        d = e4m3_to_float(b)
        print(f"  {v:>5.2f} → 0x{b:02X} → decoded: {d:.6f}")

    print("\nResetting accumulator...")
    reset_accumulator(port)

    # Test vectors: (a_float, b_float, scale_a_pow2, scale_b_pow2)
    # scale = 0 means 2^0 = 1.0 (no scaling)
    # effective product = e4m3(a) * e4m3(b) * 2^scale_a * 2^scale_b
    test_vectors = [
        (1.0,  2.0,  0,  0),   # 1.0 * 2.0 * 1 * 1 = 2.0   -> acc = 2.0
        (1.5,  2.0,  0,  0),   # 1.5 * 2.0 * 1 * 1 = 3.0   -> acc = 5.0
        (0.5,  4.0,  0,  0),   # 0.5 * 4.0 * 1 * 1 = 2.0   -> acc = 7.0
        (-1.0, 3.0,  0,  0),   # -1.0 * 3.0 * 1 * 1 = -3.0 -> acc = 4.0
        (1.0,  1.0,  1,  1),   # 1.0 * 1.0 * 2 * 2 = 4.0   -> acc = 8.0
    ]

    expected_acc = [2.0, 5.0, 7.0, 4.0, 8.0]

    print(f"\n{'A':>6} {'B':>6} {'SA':>4} {'SB':>4} "
          f"{'Exp':>7} {'Got':>10} {'Match':>6} {'RTT(us)':>10}")
    print("-" * 62)

    for i, (a_f, b_f, sa_p, sb_p) in enumerate(test_vectors):
        a_bits  = float_to_e4m3(a_f)
        b_bits  = float_to_e4m3(b_f)
        sa_bits = scale_to_e8m0(sa_p)
        sb_bits = scale_to_e8m0(sb_p)

        a_dec  = e4m3_to_float(a_bits)
        b_dec  = e4m3_to_float(b_bits)
        sa_dec = e8m0_to_float(sa_bits)
        sb_dec = e8m0_to_float(sb_bits)
        true_prod = a_dec * b_dec * sa_dec * sb_dec

        acc, rtt = send_mac(port, a_bits, b_bits, sa_bits, sb_bits)
        if acc is not None:
            match = "OK" if abs(acc - expected_acc[i]) < 0.05 else "FAIL"
            print(f"{a_f:>6.2f} {b_f:>6.2f} {sa_p:>4} {sb_p:>4} "
                  f"{expected_acc[i]:>7.3f} {acc:>10.6f} {match:>6} {rtt:>10.2f}")
        time.sleep(0.05)

    port.close()
    print("\nDone!")

if __name__ == '__main__':
    main()
