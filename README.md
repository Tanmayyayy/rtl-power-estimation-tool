# RTL Power Estimation Tool

Estimates the dynamic power of a Verilog design from its RTL, using Yosys
generic cells and SKY130 library data. Estimates are approximate and are not
signoff results.

**Status:** environment and test designs only. The power model is still being
agreed, and there is no estimator yet.

- `designs/` - test designs (`counter.v`, `alu.v`)
- `tools/setup_tools.sh` - installs the pinned Yosys 0.30+48, OpenSTA 2.4.0 and
  Verilator 5.009
- `docs/tools-guide.md` - what each tool does and how to use it

## Tools

    tools/setup_tools.sh          # once; needs Docker and x86_64 Linux
    yosys -V                      # runs without Docker
    EDA_USE_DOCKER=1 yosys -V     # same version, inside the image

SKY130 is expected at `~/.ciel/sky130A` (open_pdks 0fe599b2). The default
library is `sky130_fd_sc_hd__tt_025C_1v80.lib`.
