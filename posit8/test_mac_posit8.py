#!/usr/bin/env python3
# test_mac_posit8.py
# Send posit8 pairs to FPGA MAC unit and verify results
# Decoder mirrors the Verilog decode_a/decode_b logic exactly
# Usage: python3 test_mac_posit8.py

import serial
import struct
import time

PORT        = '/dev/ttyUSB0'
BAUDRATE    = 115200
FIXED_SCALE = 65536  # accumulator scale: 1.0 = 65536

# --------------------------------------------------------
# Posit8 decoder — mirrors Verilog decode_a exactly
# --------------------------------------------------------
def verilog_posit8_decode(bits):
    bits = bits & 0xFF
    if bits == 0x00: return 0.0
    if bits == 0x80: return float('nan')   # NaR

    sign = -1 if (bits & 0x80) else 1
    abs_bits = ((-bits) & 0x7F) if sign == -1 else (bits & 0x7F)
    if abs_bits == 0: return 0.0

    if abs_bits & 0x40:   # positive regime
        if not (abs_bits & 0x20):
            scale = 1 if (abs_bits & 0x10) else 0
            frac  = 0x80 | ((abs_bits & 0x0F) << 3)
        elif not (abs_bits & 0x10):
            scale = 3 if (abs_bits & 0x08) else 2
            frac  = 0x80 | ((abs_bits & 0x07) << 4)
        elif not (abs_bits & 0x08):
            scale = 5 if (abs_bits & 0x04) else 4
            frac  = 0x80 | ((abs_bits & 0x03) << 5)
        elif not (abs_bits & 0x04):
            scale = 7 if (abs_bits & 0x02) else 6
            frac  = 0x80 | ((abs_bits & 0x01) << 6)
        elif not (abs_bits & 0x02):
            scale = 9 if (abs_bits & 0x01) else 8
            frac  = 0x80
        elif not (abs_bits & 0x01):
            scale = 10; frac = 0x80
        else:
            scale = 12; frac = 0x80
    else:                  # negative regime
        if abs_bits & 0x20:
            scale = -1 if (abs_bits & 0x10) else -2
            frac  = 0x80 | ((abs_bits & 0x0F) << 3)
        elif abs_bits & 0x10:
            scale = -3 if (abs_bits & 0x08) else -4
            frac  = 0x80 | ((abs_bits & 0x07) << 4)
        elif abs_bits & 0x08:
            scale = -5 if (abs_bits & 0x04) else -6
            frac  = 0x80 | ((abs_bits & 0x03) << 5)
        elif abs_bits & 0x04:
            scale = -7 if (abs_bits & 0x02) else -8
            frac  = 0x80 | ((abs_bits & 0x01) << 6)
        elif abs_bits & 0x02:
            scale = -9 if (abs_bits & 0x01) else -10
            frac  = 0x80
        else:
            scale = -12; frac = 0x80

    return sign * (frac / 128.0) * (2.0 ** scale)

def float_to_posit8(f):
    """Find closest posit8 encoding using Verilog value table"""
    best = min(range(256), key=lambda b: abs(verilog_posit8_decode(b) - f)
               if not (b & 0x80 and b != 0x80) or f < 0 else float('inf'))
    return best

def bytes_to_uint32(b):
    return struct.unpack('>I', b)[0]

def fixed_to_float(raw):
    """Convert raw accumulator output to float"""
    if raw & 0x80000000:
        raw = raw - (1 << 32)
    return raw / FIXED_SCALE

def send_mac(port, a_bits, b_bits):
    port.reset_input_buffer()
    start = time.perf_counter()
    port.write(bytes([a_bits & 0xFF, b_bits & 0xFF]))
    response = port.read(4)
    end = time.perf_counter()
    if len(response) != 4:
        print(f"  ERROR: Expected 4 bytes, got {len(response)}")
        return None, None
    return bytes_to_uint32(response), (end - start) * 1e6

def reset_accumulator(port):
    port.reset_input_buffer()
    port.write(b'R')
    time.sleep(0.5)
    port.reset_input_buffer()

def main():
    print(f"Connecting to {PORT} at {BAUDRATE} baud...")
    port = serial.Serial(PORT, baudrate=BAUDRATE, timeout=2.0)
    time.sleep(0.2)

    print("\nPosit8 value table (Verilog interpretation):")
    for b in [0x10, 0x20, 0x30, 0x40, 0x50, 0x60, 0x70]:
        v = verilog_posit8_decode(b)
        nv = verilog_posit8_decode(b | 0x80)
        print(f"  0x{b:02X} = {v:>8.5f}    0x{b|0x80:02X} = {nv:>9.5f}")

    print("\nResetting accumulator...")
    reset_accumulator(port)

    # Use exact posit8 values only — no approximation
    # 0x40=1.0, 0x50=2.0, 0x60=4.0, 0x30=0.5, 0xC0=-1.0, 0xD0=-2.0
    test_vectors = [
        (0x40, 0x50),   # 1.0 *  2.0 =  2.0  -> acc =  2.0
        (0x40, 0x40),   # 1.0 *  1.0 =  1.0  -> acc =  3.0
        (0xC0, 0x40),   # -1.0 * 1.0 = -1.0  -> acc =  2.0
        (0x30, 0x50),   # 0.5 *  2.0 =  1.0  -> acc =  3.0
        (0x50, 0x50),   # 2.0 *  2.0 =  4.0  -> acc =  7.0
    ]

    expected_acc = [2.0, 3.0, 2.0, 3.0, 7.0]

    print(f"\n{'A_bits':>8} {'A_val':>8} {'B_bits':>8} {'B_val':>8} "
          f"{'Exp':>7} {'Got':>10} {'Match':>6} {'RTT(us)':>10}")
    print("-" * 78)

    for i, (a_b, b_b) in enumerate(test_vectors):
        a_v = verilog_posit8_decode(a_b)
        b_v = verilog_posit8_decode(b_b)
        raw, rtt = send_mac(port, a_b, b_b)
        if raw is not None:
            got = fixed_to_float(raw)
            match = "OK" if abs(got - expected_acc[i]) < 0.01 else "FAIL"
            print(f"{hex(a_b):>8} {a_v:>8.4f} {hex(b_b):>8} {b_v:>8.4f} "
                  f"{expected_acc[i]:>7.3f} {got:>10.6f} {match:>6} {rtt:>10.2f}")
        time.sleep(0.05)

    port.close()
    print("\nDone!")

if __name__ == '__main__':
    main()
