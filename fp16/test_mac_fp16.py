#!/usr/bin/env python3
# test_mac_fp16.py
# Send FP16 pairs to FPGA MAC unit and verify results
# Usage: python3 test_mac_fp16.py

import serial
import struct
import time

PORT     = '/dev/ttyUSB0'
BAUDRATE = 115200

def float_to_fp16(f):
    """Convert Python float to FP16 (IEEE 754 half precision)"""
    # Python struct supports 'e' format for float16 since Python 3.6
    return struct.unpack('H', struct.pack('e', f))[0]

def fp16_to_float(fp16):
    """Convert FP16 to Python float"""
    return struct.unpack('e', struct.pack('H', fp16))[0]

def bytes_to_float32(b):
    """Convert 4 bytes MSB first to float32"""
    return struct.unpack('>f', b)[0]

def send_mac(port, a_float, b_float):
    """Send a and b to FPGA, return acc result and round trip time"""
    a_fp16 = float_to_fp16(a_float)
    b_fp16 = float_to_fp16(b_float)

    payload = bytes([
        (a_fp16 >> 8) & 0xFF,
        a_fp16 & 0xFF,
        (b_fp16 >> 8) & 0xFF,
        b_fp16 & 0xFF
    ])

    # Flush stale data before sending
    port.reset_input_buffer()

    start = time.perf_counter()
    port.write(payload)

    # Read 4 bytes response
    response = port.read(4)
    end = time.perf_counter()

    if len(response) != 4:
        print(f"  ERROR: Expected 4 bytes, got {len(response)}")
        return None, None

    acc = bytes_to_float32(response)
    round_trip_us = (end - start) * 1e6

    return acc, round_trip_us

def reset_accumulator(port):
    """Send 'R' to reset the MAC accumulator"""
    port.reset_input_buffer()
    port.write(b'R')
    time.sleep(0.5)
    port.reset_input_buffer()

def main():
    print(f"Connecting to {PORT} at {BAUDRATE} baud...")
    port = serial.Serial(PORT, baudrate=BAUDRATE, timeout=2.0)
    time.sleep(0.2)

    print("Resetting accumulator...")
    reset_accumulator(port)

    # Test cases
    test_vectors = [
        (1.0,   2.0),   # 1.0  * 2.0 = 2.0   -> acc = 2.0
        (1.5,   2.0),   # 1.5  * 2.0 = 3.0   -> acc = 5.0
        (0.5,   4.0),   # 0.5  * 4.0 = 2.0   -> acc = 7.0
        (-1.0,  3.0),   # -1.0 * 3.0 = -3.0  -> acc = 4.0
    ]

    expected = [2.0, 5.0, 7.0, 4.0]

    print(f"\n{'A':>8} {'B':>8} {'Expected':>10} {'ACC':>12} {'Match':>6} {'RTT(us)':>10}")
    print("-" * 60)

    for i, (a, b) in enumerate(test_vectors):
        # Show FP16 encoding for verification
        a_fp16 = float_to_fp16(a)
        b_fp16 = float_to_fp16(b)
        acc, rtt = send_mac(port, a, b)
        if acc is not None:
            match = "OK" if abs(acc - expected[i]) < 0.1 else "FAIL"
            print(f"{a:>8.4f} {b:>8.4f} {expected[i]:>10.4f} {acc:>12.6f} {match:>6} {rtt:>10.2f}")
        time.sleep(0.05)

    port.close()
    print("\nDone!")

if __name__ == '__main__':
    main()
