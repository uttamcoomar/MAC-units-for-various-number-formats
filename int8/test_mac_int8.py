#!/usr/bin/env python3
# test_mac_int8.py
# Send INT8 pairs to FPGA MAC unit and verify results
# Usage: python3 test_mac_int8.py

import serial
import struct
import time

PORT     = '/dev/ttyUSB0'
BAUDRATE = 115200

def int8_to_byte(n):
    """Convert signed int8 to unsigned byte for transmission"""
    return struct.pack('b', n)[0]

def bytes_to_int32(b):
    """Convert 4 bytes MSB first to signed int32"""
    return struct.unpack('>i', b)[0]

def send_mac(port, a_int, b_int):
    """Send a and b to FPGA, return acc result and round trip time"""
    payload = bytes([
        int8_to_byte(a_int),
        int8_to_byte(b_int)
    ])

    port.reset_input_buffer()

    start = time.perf_counter()
    port.write(payload)

    response = port.read(4)
    end = time.perf_counter()

    if len(response) != 4:
        print(f"  ERROR: Expected 4 bytes, got {len(response)}")
        return None, None

    acc = bytes_to_int32(response)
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

    # Test cases — signed integers
    # Expected: running accumulation of a*b
    test_vectors = [
        ( 2,   3),   #  2 *  3 =   6  -> acc =   6
        ( 4,   5),   #  4 *  5 =  20  -> acc =  26
        (-3,   7),   # -3 *  7 = -21  -> acc =   5
        (-4,  -4),   # -4 * -4 =  16  -> acc =  21
        (127, 127),  # 127*127 = 16129 -> acc = 16150
    ]

    expected = [6, 26, 5, 21, 16150]

    print(f"\n{'A':>6} {'B':>6} {'Expected':>10} {'ACC':>10} {'Match':>6} {'RTT(us)':>10}")
    print("-" * 55)

    for i, (a, b) in enumerate(test_vectors):
        acc, rtt = send_mac(port, a, b)
        if acc is not None:
            match = "OK" if acc == expected[i] else "FAIL"
            print(f"{a:>6} {b:>6} {expected[i]:>10} {acc:>10} {match:>6} {rtt:>10.2f}")
        time.sleep(0.05)

    port.close()
    print("\nDone!")

if __name__ == '__main__':
    main()
