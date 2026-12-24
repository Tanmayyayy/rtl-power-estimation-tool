# RTL Power Estimation Tool

Estimates the dynamic power of a Verilog design from its RTL, using Yosys
generic cells and SKY130 library data. Estimates are approximate and are not
signoff results.

**Status:** the estimator works from a window and from the command line, and reports
leakage separately. A separate short-circuit figure may come later.

## Use the window

    ./rtlpower-gui

Add your Verilog files, check the top module, frequency, voltage and activity, then
press Run. You can also name the files when you start it, as in
`./rtlpower-gui designs/fifo.v`. It needs Tk (`sudo apt install tk`).

## Use the command line

    ./rtlpower --top counter --freq 100 --activity 0.25 designs/counter.v

`--activity` is the chance that an input bit changes in a clock cycle (0.5 is random
data). If you have a testbench, the tool can measure the activity instead:

    ./rtlpower --top counter --freq 100 --testbench designs/counter_tb.v designs/counter.v

A design made of several modules needs all of its files. `--top` is optional: without
it, the tool finds the top module by itself. If the files hold several separate
designs, each one gets its own estimate, and they are never added together:

    ./rtlpower --freq 100 designs/fsm.v designs/fifo.v
    ./rtlpower --freq 100 designs/dsp.v designs/fifo.v designs/mac.v designs/multiplier.v designs/alu.v

Add `--out DIR` to save the report as text and JSON. `./rtlpower --help` lists
every option.

On two real open-source designs, a processor and an AES core, the estimate took 1.6 s and
5.1 s. Full synthesis plus OpenSTA took 8 s and 56 s. `docs/power-model.md` has the
details and the power differences.

Check that everything works:

    python3 -m unittest discover tests

## Contents

- `rtlpower` - the command: checks the inputs and runs Yosys, then the engine (Perl)
- `rtlpower-gui` - the window: runs `rtlpower` and shows its report (Tcl/Tk)
- `engine/` - reads the netlist, classifies cells, calculates power, writes the report (Python)
- `calibration/` - measures the SKY130 energies and compares power, run time and
  memory with Yosys synthesis and OpenSTA
- `designs/` - test designs and example testbenches (`*_tb.v`). `two_counters`, `mac` and
  `dsp` are built from the other modules; the top of each file says which it needs
- `docs/power-model.md` - the method, its results and its limits
- `docs/tools-guide.md` - what each tool does and how to use it
- `tools/setup_tools.sh` - installs the pinned Yosys 0.30+48, and with `--all`
  also OpenSTA 2.4.0 and Verilator 5.009

## Tools

    tools/setup_tools.sh          # once; needs x86_64 Linux, not Docker
    yosys -V                      # runs without Docker
    EDA_USE_DOCKER=1 yosys -V     # same version, inside the image

SKY130 is expected at `~/.ciel/sky130A` (open_pdks 0fe599b2). The default
library is `sky130_fd_sc_hd__tt_025C_1v80.lib`.
