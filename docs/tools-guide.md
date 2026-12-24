# Tools guide

What each chip design tool used around this project does, and how to start it. "The VM"
is the Ubuntu 22.04 machine the project was built on. The commands were checked there on
2026-12-24, except where marked.

## At a glance

| Tool | Version | What it does | Needs Docker? |
|---|---|---|---|
| Yosys | 0.30+48 | Turns Verilog into a netlist | No |
| OpenSTA (`sta`) | 2.4.0 | Timing and power analysis of a gate-level netlist | No |
| Icarus Verilog | 11.0 | Simulates Verilog | No |
| Verilator | 5.009 | Checks Verilog for mistakes; fast simulation | No |
| GTKWave | 3.3.104 | Shows simulation waveforms | No |
| KLayout | 0.30.8 | Views chip layouts (GDS files) | No |
| OpenLane | 1.0.2 | Runs the whole RTL-to-GDSII flow | Yes |
| OpenROAD | in the image | Floorplan, placement, clock tree, routing | Yes |
| Magic | 8.3.413 | Layout editor, design-rule check (DRC), SPICE extraction | Yes |
| Netgen | in the image | Checks that layout and netlist match (LVS) | Yes |

**To make an estimate, this project needs Yosys, Perl and Python.** The window also needs Tk,
and the testbench option needs Icarus Verilog. OpenSTA is used only to measure the energies
and to check the results. The other tools are for looking at designs and for RTL-to-GDSII work.

## Why some tools need Docker

Ubuntu does not include the versions OpenLane was tested with, so OpenLane ships
them all in one Docker image. An image is a set of plain archives, so
`tools/setup_tools.sh --all` downloads the few archives that hold Yosys, OpenSTA and
Verilator, checks them, and unpacks those programs. It does not need Docker, and the
three are the same version with or without it.
Magic, Netgen and OpenROAD stay in the image because this project does not use
them.

## Why KLayout exists twice

The VM has KLayout 0.30.8 and the OpenLane image has 0.28.2. OpenLane was tested
with its own copy, and the VM copy lets you view layouts without starting Docker.
They cannot clash, because the image is isolated.

## Without Docker

Check a design for mistakes, then simulate it and view the waveform. `tb.v` is a
testbench you write, which must call `$dumpfile("counter.vcd")` and `$dumpvars`:

    verilator --lint-only -Wall designs/counter.v
    iverilog -o counter.out designs/counter.v tb.v
    vvp counter.out
    gtkwave counter.vcd          # opens a window; not tested

See the generic cells Yosys makes:

    yosys -p "read_verilog designs/counter.v; hierarchy -check -top counter; proc; opt_clean; stat"

Start OpenSTA (type `exit` to leave):

    sta

Open a finished layout with SKY130 colours. The layer file and layout were tested
without a window:

    klayout -l ~/.ciel/sky130A/libs.tech/klayout/tech/sky130A.lyp <file>.gds

## With Docker

Run the pinned Yosys, OpenSTA or Verilator inside the image:

    EDA_USE_DOCKER=1 yosys -V

For everything else, open a shell inside the image. Type `exit` to leave:

    cd ~/OpenLane
    make mount

Inside that shell, `~/OpenLane` appears as `/openlane`:

    # Magic, with the SKY130 setup
    magic -d X11 -rcfile $PDK_ROOT/sky130A/libs.tech/magic/sky130A.magicrc <file>.mag

    # Netgen: compare a layout netlist with a Verilog netlist
    netgen -batch lvs "<layout>.spice <top>" "<netlist>.v <top>" \
        $PDK_ROOT/sky130A/libs.tech/netgen/sky130A_setup.tcl /tmp/lvs.txt

    # OpenROAD
    openroad

## A new design in OpenLane

1. In the `make mount` shell, create the design:

       ./flow.tcl -design my_design -init_design_config -add_to_designs

2. On the VM, copy your Verilog into `~/OpenLane/designs/my_design/src/`.
3. Edit `~/OpenLane/designs/my_design/config.json`. `DESIGN_NAME` must be the top
   module name. Set `CLOCK_PORT` and `CLOCK_PERIOD` (in ns).
4. Back in the `make mount` shell, run it:

       ./flow.tcl -design my_design -tag run1

5. Results are in `~/OpenLane/designs/my_design/runs/run1/`: the layout is in
   `results/final/gds/`, and the timing and power reports are in `reports/signoff/`.

**Very small designs fail at the power grid step** because the automatic chip size
is too small. The 8-bit counter failed this way and passed after adding this to
`config.json`:

    "FP_SIZING": "absolute",
    "DIE_AREA": "0 0 100 100",
    "FP_PDN_VOFFSET": 7,
    "FP_PDN_HOFFSET": 7,
    "FP_PDN_SKIPTRIM": true

## If something stops working

- **`yosys`, `sta` or `verilator` not found:** open a new terminal, or run
  `tools/setup_tools.sh --all` again. Without `--all` it installs only Yosys.
- **OpenLane image missing:** `cd ~/OpenLane` and run `make pull-openlane`, which downloads
  it again. Only the tools marked "Yes" in the table need it.
- **Free disk space:** `docker system prune -a` also deletes the OpenLane image
  if nothing is using it. Yosys, OpenSTA and Verilator keep working without it.

## The GUI

`./rtlpower-gui` is written in Tcl/Tk (Tk 8.6.12). It runs the `rtlpower` command and
shows the report, so the window and the command line always give the same numbers.
Its colours and sizes are set at the top of the file, and each part of the window is
built by its own procedure (`buildFiles`, `buildDesign` and so on).
