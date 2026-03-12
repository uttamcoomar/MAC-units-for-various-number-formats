# Makefile for ULX3S ECP5 85F — FP16 MAC UART wrapper
# Usage:
#   make                    — build default design
#   make flash              — bulk erase flash then program
#   make sram               — load to SRAM only (volatile, fast)
#   make clean              — remove generated files

DESIGN  ?= top
TOP     ?= $(DESIGN)
LPF     ?= ulx3s.lpf
PACKAGE  = CABGA381
BOARD    = ulx3s_dfu

SOURCES  = uart_rx.v uart_tx.v mac_fp16.v top.v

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
flash: $(DESIGN).bit
	openFPGALoader -b $(BOARD) --bulk-erase
	openFPGALoader -b $(BOARD) -f $(DESIGN).bit

sram: $(DESIGN).bit
	openFPGALoader -b $(BOARD) $(DESIGN).bit

clean:
	rm -f *.json *.config *.bit *.svf *.cf

.PHONY: all flash sram clean
