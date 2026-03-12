#!/usr/bin/env python3
# test_mac_lns8.py
# Send LNS8 pairs to FPGA MAC unit and verify results
# LNS8: 1 sign bit + 7-bit log magnitude
# Input encoding:  value = (-1)^sign * 2^((log - 96) / 16)  for log != 0
# Output encoding: value = (-1)^sign * 2^((acc_log - 9216) / 256)
# Usage: python3 test_mac_lns8.py

import serial
import struct
import time

PORT     = '/dev/ttyUSB0'
BAUDRATE = 115200

# Input encoding constants
IN_BIAS  = 96    # log value for 1.0
IN_SCALE = 16    # log units per octave

# Internal accumulator constants (derived from f_val[0]=256 and s2_log formula)
INT_BIAS  = 9216   # acc_log value for 1.0
INT_SCALE = 256    # internal log units per octave

# --------------------------------------------------------
# LNS8 input encoder/decoder
# --------------------------------------------------------
def lns8_to_float(bits):
    bits = bits & 0xFF
    if bits == 0x00: return 0.0
    sign   = -1 if (bits & 0x80) else 1
    log_m  = bits & 0x7F
    if log_m == 0: return 0.0
    return sign * (2.0 ** ((log_m - IN_BIAS) / IN_SCALE))

def float_to_lns8(f):
    """Find closest LNS8 encoding"""
    if f == 0.0: return 0x00
    sign_bit = 0x80 if f < 0 else 0x00
    f = abs(f)
    import math
    log_m = round(math.log2(f) * IN_SCALE + IN_BIAS)
    log_m = max(1, min(127, log_m))
    return sign_bit | log_m

def acc_to_float(acc_raw):
    """Decode 16-bit acc output to float"""
    acc_raw = acc_raw & 0xFFFF
    if acc_raw == 0: return 0.0
    sign    = -1 if (acc_raw & 0x8000) else 1
    acc_log = acc_raw & 0x7FFF
    if acc_log == 0: return 0.0
    return sign * (2.0 ** ((acc_log - INT_BIAS) / INT_SCALE))

def bytes_to_uint16(b):
    return struct.unpack('>H', b)[0]

def send_mac(port, a_bits, b_bits):
    port.reset_input_buffer()
    start = time.perf_counter()
    port.write(bytes([a_bits & 0xFF, b_bits & 0xFF]))
    response = port.read(2)   # only 2 bytes!
    end = time.perf_counter()
    if len(response) != 2:
        print(f"  ERROR: Expected 2 bytes, got {len(response)}")
        return None, None
    return bytes_to_uint16(response), (end - start) * 1e6

def reset_accumulator(port):
    port.reset_input_buffer()
    port.write(b'R')
    time.sleep(0.5)
    port.reset_input_buffer()

def main():
    print(f"Connecting to {PORT} at {BAUDRATE} baud...")
    port = serial.Serial(PORT, baudrate=BAUDRATE, timeout=2.0)
    time.sleep(0.2)

    print("\nLNS8 input value table:")
    for log in [32, 48, 64, 80, 96, 112, 127]:
        v = lns8_to_float(log)
        print(f"  0x{log:02X} = {v:.6f}")

    print("\nResetting accumulator...")
    reset_accumulator(port)

    # Use exact LNS8 encodings — powers of 2 are exact
    # 0x60=1.0, 0x70=2.0, 0x50=0.5, 0xE0=-1.0, 0x80=4.0(log=128 but sign bit!)
    # Note: 0x80 has sign=1, log=0 → zero! Use 0x7F for max positive
    # 4.0 = 2^2 → log = 96 + 2*16 = 128 → but that's 0x80 which is sign=1,log=0!
    # So 4.0 is not exactly representable — use log=127 for closest or log=112 for 2.0
    # Actually 4.0: log_m = 128 overflows 7 bits. Max is log=127 = 2^((127-96)/16) = 2^1.9375 ≈ 3.93
    # Use 2.0 * 2.0 = 4.0 as a test but expect approx result

    test_vectors = [
        (0x60, 0x70),   # 1.0 *  2.0 =  2.0  -> acc =  2.0
        (0x60, 0x60),   # 1.0 *  1.0 =  1.0  -> acc =  3.0
        (0xE0, 0x60),   # -1.0 * 1.0 = -1.0  -> acc =  2.0
        (0x50, 0x70),   # 0.5 *  2.0 =  1.0  -> acc =  3.0
        (0x70, 0x70),   # 2.0 *  2.0 =  4.0  -> acc =  7.0
    ]

    expected_acc = [2.0, 3.0, 2.0, 3.0, 7.0]

    print(f"\n{'A_bits':>8} {'A_val':>8} {'B_bits':>8} {'B_val':>8} "
          f"{'Exp':>7} {'Got':>10} {'Match':>6} {'RTT(us)':>10}")
    print("-" * 78)

    for i, (a_b, b_b) in enumerate(test_vectors):
        a_v = lns8_to_float(a_b)
        b_v = lns8_to_float(b_b)
        raw, rtt = send_mac(port, a_b, b_b)
        if raw is not None:
            got = acc_to_float(raw)
            rel_err = abs(got - expected_acc[i]) / expected_acc[i] if expected_acc[i] != 0 else abs(got)
            match = f"OK({rel_err*100:.1f}%)" if rel_err < 0.05 else "FAIL"
            print(f"{hex(a_b):>8} {a_v:>8.4f} {hex(b_b):>8} {b_v:>8.4f} "
                  f"{expected_acc[i]:>7.3f} {got:>10.6f} {match:>6} {rtt:>10.2f}")
        time.sleep(0.05)

    port.close()
    print("\nDone!")

if __name__ == '__main__':
    main()
