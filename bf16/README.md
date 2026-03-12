# BF16 MAC Unit — ULX3S FPGA Test Project

## Overview

Tests a 3-stage pipelined BF16 multiply-accumulate unit on the Radiona ULX3S
(ECP5 85F) using the open-source toolchain (yosys + nextpnr + openFPGALoader).

The design wraps the MAC with a UART interface so a host PC can send BF16
operand pairs and read back the FP32 accumulator.

## Files

| File          | Description                                         |
|---------------|-----------------------------------------------------|
| `mac_bf16.v`  | BF16 MAC unit (MyHDL-generated)                     |
| `uart_rx.v`   | UART receiver, 115200 8N1                           |
| `uart_tx.v`   | UART transmitter, 115200 8N1                        |
| `top.v`       | Top-level: state machine bridging UART ↔ MAC        |
| `ulx3s.lpf`   | Pin constraints for ULX3S v3.x (ECP5 85F)          |
| `Makefile`     | Build flow: synth → PnR → bitstream → flash        |
| `test_mac_bf16.py` | Python host script for functional testing over UART |

## Prerequisites

- yosys, nextpnr-ecp5, ecppack (from prjtrellis), openFPGALoader
- Python 3 with `pyserial` (`pip install pyserial`)

## Build

```bash
# Full build (synthesis + place & route + bitstream)
make

# Program SRAM (volatile, fast iteration)
make prog

# Write to flash (persists across power cycles)
make flash
```

## Resource & Timing Reports

After `make`, check:

- **synth.log** — yosys utilization (LUTs, FFs, DSPs)
- **pnr.log** — nextpnr Fmax and detailed timing

Key lines to look for:

```
grep "Number of cells" synth.log
grep "Fmax" pnr.log
```

## Functional Testing

1. Flash the bitstream to the board.
2. Connect via USB (the ULX3S FTDI appears as `/dev/ttyUSB0`).
3. Run the test script:

```bash
python3 test_mac.py --port /dev/ttyUSB0
```

The script runs five tests: single MAC, accumulation, negative numbers,
an 8-element dot product, and a throughput measurement.

## UART Protocol

| Command | Bytes sent             | Response           |
|---------|------------------------|--------------------|
| `0x01`  | `a_hi a_lo b_hi b_lo`  | 4 bytes of `acc`   |
| `0x02`  | (none)                 | `0x00` (ack)       |

Accumulator output is 32-bit FP32 (1s + 8e + 23m), sent MSB first.

## Reset

- **BTN0** on the ULX3S resets the entire design (including accumulator).
- **CMD 0x02** over UART resets only the accumulator.
