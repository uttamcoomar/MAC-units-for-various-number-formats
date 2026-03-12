# Makefile for ULX3S ECP5 85F
# Usage:
#   make                    — build default design (set DESIGN below)
#   make DESIGN=top         — build top.v with top module
#   make flash DESIGN=top   — bulk erase flash then program
#   make sram  DESIGN=top   — load to SRAM only (volatile, fast)
#   make clean              — remove generated files

DESIGN  ?= top
TOP     ?= $(DESIGN)
LPF     ?= ulx3s.lpf
PACKAGE  = CABGA381
BOARD    = ulx3s

# Collect all .v files or specify explicitly
# SOURCES = uart_rx.v uart_tx.v mac_bf16.v top.v
SOURCES ?= $(wildcard *.v)

# -------------------------------------------------------
# Build flow
# -------------------------------------------------------

$(DESIGN).json: $(SOURCES)
	yosys -p "read_verilog $(SOURCES); synth_ecp5 -top $(TOP) -json $(DESIGN).json"

$(DESIGN).config: $(DESIGN).json $(LPF)
	nextpnr-ecp5 \
		--85k \
		--package $(PACKAGE) \
		--json $(DESIGN).json \
		--lpf $(LPF) \
		--textcfg $(DESIGN).config

$(DESIGN).bit: $(DESIGN).config
	ecppack --svf $(DESIGN).svf $(DESIGN).config $(DESIGN).bit

all: $(DESIGN).bit

# -------------------------------------------------------
# Programming targets
# -------------------------------------------------------

# Bulk erase flash then write — use when flash is write-protected
flash: $(DESIGN).bit
	openFPGALoader -b $(BOARD) --bulk-erase
	openFPGALoader -b $(BOARD) -f $(DESIGN).bit

# Write to SRAM only — volatile, lost on power cycle, faster
sram: $(DESIGN).bit
	openFPGALoader -b $(BOARD) $(DESIGN).bit

# -------------------------------------------------------
clean:
	rm -f *.json *.config *.bit *.svf *.cf

.PHONY: all flash sram clean
