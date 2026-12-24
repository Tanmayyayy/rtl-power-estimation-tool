# RTL Power Estimation Tool

Estimates the dynamic power of a Verilog design from its RTL, using Yosys
generic cells and SKY130 library data. Estimates are approximate and are not
signoff results.

**Status:** version one of the estimator works from the command line and reports
leakage separately. The GUI and a separate short-circuit figure come later.

## Use

    ./rtlpower --top counter --freq 100 --activity 0.25 designs/counter.v

`--activity` is the chance that an input bit changes in a clock cycle (0.5 is random
data). If you have a testbench, the tool can measure the activity instead:

    ./rtlpower --top counter --freq 100 --testbench designs/counter_tb.v designs/counter.v

Add `--out DIR` to save the report as text and JSON. `./rtlpower --help` lists
every option.

Check that everything works:

    python3 -m unittest discover tests

## Contents

- `rtlpower` - the command: checks the inputs and runs Yosys, then the engine (Perl)
- `engine/` - reads the netlist, classifies cells, calculates power, writes the report (Python)
- `calibration/` - measures the SKY130 energies and compares estimates with OpenSTA
- `designs/` - test designs and an example testbench
- `docs/power-model.md` - the method, its results and its limits
- `docs/tools-guide.md` - what each tool does and how to use it
- `tools/setup_tools.sh` - installs the pinned Yosys 0.30+48, OpenSTA 2.4.0 and
  Verilator 5.009

## Tools

    tools/setup_tools.sh          # once; needs Docker and x86_64 Linux
    yosys -V                      # runs without Docker
    EDA_USE_DOCKER=1 yosys -V     # same version, inside the image

SKY130 is expected at `~/.ciel/sky130A` (open_pdks 0fe599b2). The default
library is `sky130_fd_sc_hd__tt_025C_1v80.lib`.
