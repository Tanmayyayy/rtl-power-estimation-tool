# RTL Power Estimation Tool

Estimates how much power a Verilog design will use, straight from its RTL, without
running full synthesis. It reports dynamic power, a breakdown of where it goes, and
leakage, for the open-source SKY130 process.

![The window after estimating three separate designs](docs/images/gui.png)

## Why

The usual way to get a power number is to synthesise the design to real library cells
and run a power tool on the result. That is slow on large designs, so it tends to happen
late. This tool stops much earlier in the flow and uses energies measured once from
SKY130, which makes it quick enough to compare ideas while still writing the RTL.

**The results are approximate.** They are for comparing designs early, not for signoff.

## Results

Each design was also taken through full Yosys synthesis to SKY130 and an OpenSTA power
report, on the same machine. Seven of these 13 designs are open-source projects by other
people.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/results-dark.svg">
  <img alt="Speed and accuracy for 13 designs. The tool is 5 to 114 times faster. With a testbench, 11 of the 13 are between 1% low and 18% high." src="docs/images/results-light.svg">
</picture>

| Design | This tool | Synthesis + OpenSTA | Power, one activity number | Power, with a testbench |
| --- | --- | --- | --- | --- |
| PicoRV32, a small processor | 1.7 s | 9.2 s | +5% | +12% |
| SHA-512 | 1.1 s | 20 s | +2% | +7% |
| AES, a few steps per cycle | 6.1 s | 62 s | -20% | -1% |
| biRISC-V, a larger processor | 9.9 s | 141 s | +5% | +14% |
| AES, a new block every cycle | 1.3 s | 150 s | +44% | +39% |

The last two columns show how far the dynamic power is from OpenSTA.

**Where it is useful**

- Designs of thousands of cells or more, where a synthesis run takes from ten seconds to
  minutes. The tool was 5 to 22 times faster on 12 of the 13 designs, and used less memory
  on all of them.
- Comparing versions of a design while the RTL is still changing, and seeing which
  kinds of operation use the most power.

**Where it is weak**

- Busy designs with a lot of logic between registers read high: up to 39% with a testbench
  and 45% with one number. The likely reason is that synthesis shares gates that the model
  counts separately.
- On very small designs, full synthesis takes under a second anyway.
- Leakage is only a rough figure, from 1% high to about double.
- The one-number results were given each design's real average activity. A guessed activity
  can be much further off. A testbench avoids the guess, but its simulation takes extra
  time that is not in the table.

OpenSTA is not a real chip either: neither side includes wires, clock buffers or glitches.
All the measurements are in [docs/power-model.md](docs/power-model.md).

## Install

You need x86_64 Linux. These steps were tested on clean installs of Ubuntu 22.04 and 24.04.

    sudo apt install git curl perl python3 iverilog tk
    git clone https://github.com/Tanmayyayy/rtl-power-estimation-tool.git
    cd rtl-power-estimation-tool
    tools/setup_tools.sh
    export PATH="$HOME/.local/bin:$PATH"

`setup_tools.sh` downloads one fixed version of Yosys (220 MB) and checks it. Docker is not
needed.

Check that it works:

    python3 -m unittest discover tests

You do not need the SKY130 files to use the tool, because the measured energies are
included.

## Use

**In a window:**

    ./rtlpower-gui designs/fsm.v designs/fifo.v

Press **Run**. You can also start it without files and add them there.

**On the command line:**

    ./rtlpower --top counter --freq 100 --activity 0.25 designs/counter.v

- `--activity` is the chance that an input bit changes in a clock cycle. Random data is 0.5.
- `--testbench designs/counter_tb.v` measures the real activity instead, by simulating
  your testbench. Then you do not have to guess it.
- `--top` is optional. Without it, the tool finds the top module. If the files hold several
  separate designs, each one gets its own estimate.
- `--out DIR` saves the report as text and JSON.

A design made of several modules needs all of its files:

    ./rtlpower --freq 100 designs/dsp.v designs/fifo.v designs/mac.v designs/multiplier.v designs/alu.v

`./rtlpower --help` lists every option.

## How it works

```mermaid
flowchart LR
    V[Verilog] --> Y[Yosys: generic cells<br>adders, muxes, registers]
    Y --> C[Classify each cell<br>by type and width]
    A[Activity: one number<br>or a testbench] --> P
    C --> P[Power model]
    T[Energy table<br>measured from SKY130] --> P
    P --> R[Report]
```

    P = f x (VDD / 1.8)^2 x [ register bits x E_clk + sum of E_cell(size, activity) ]

1. **Yosys stops at generic cells**, such as "a 16-bit adder", and skips the slow step of
   turning them into gates.
2. **Each cell gets an energy from a table.** To build it, small blocks of every type were
   mapped to SKY130, simulated with random data and measured with OpenSTA. No energy is
   typed in by hand or adjusted to make a design match.
3. **The energies are added up** and scaled by the clock frequency and supply voltage.

A cell with no measured energy, such as a divider, is never guessed. It is listed, and the
result is marked incomplete.

## Limits

- Wires, clock tree buffers and glitches are not included.
- Dynamic energies are for a typical chip at 25 C. Leakage is given at 25 C and 100 C.
- Short-circuit power is part of the dynamic figure, because the SKY130 library does not
  separate them.
- Dividers, latches and memory macros are not supported.
- It was tested on 18 designs. That does not prove an accuracy figure for other designs.

## What is in here

| Path | What it does |
| --- | --- |
| `rtlpower` | The command: checks the inputs and runs Yosys, then the engine (Perl) |
| `rtlpower-gui` | The window, which runs `rtlpower` underneath (Tcl/Tk) |
| `engine/` | Reads the netlist, classifies cells, calculates power, writes reports (Python) |
| `calibration/` | Measures the energies, and compares results with OpenSTA |
| `designs/` | Example designs and testbenches (`*_tb.v`) |
| `tests/` | Automated tests |
| `docs/power-model.md` | The method, all results and their limits |
| `docs/problems-and-fixes.md` | What went wrong while building it, and how it was fixed |
| `docs/tools-guide.md` | What each chip design tool does and how to use it |

## Repeat the measurements

This also needs OpenSTA (130 MB more to download) and the SKY130 library, installed with
[Ciel](https://github.com/fossi-foundation/ciel) (about 2 GB on disk):

    tools/setup_tools.sh --all
    python3 -m pip install --user ciel
    ciel enable --pdk-family sky130 0fe599b2afb6708d281543108caf8310912f54af

    calibration/calibrate.py        # measure the energy table again
    calibration/compare.py          # compare the example designs with OpenSTA
    calibration/benchmark.py        # the bigger designs; downloads them, about 40 minutes
    calibration/chart.py            # draw the chart from the tables in docs/power-model.md

## Credits

Built on [Yosys](https://github.com/YosysHQ/yosys),
[OpenSTA](https://github.com/The-OpenROAD-Project/OpenSTA),
[Icarus Verilog](https://github.com/steveicarus/iverilog) and
[OpenLane](https://github.com/The-OpenROAD-Project/OpenLane). The energy table is measured
from the [SkyWater SKY130](https://github.com/google/skywater-pdk) standard cell library.

The benchmark downloads these designs, which are not included here:
[PicoRV32](https://github.com/YosysHQ/picorv32),
[biRISC-V](https://github.com/ultraembedded/biriscv),
[AES](https://github.com/secworks/aes), [SHA-512](https://github.com/secworks/sha512) and
[ChaCha](https://github.com/secworks/chacha) by secworks,
[tiny_aes](https://github.com/freecores/tiny_aes) and the
[r22sdf FFT](https://github.com/nanamake/r22sdf).

## Licence

The code and documents in this repository are under the [MIT licence](LICENSE). It does not
cover the tools, the SKY130 library or the benchmark designs. They are downloaded
separately and keep their own licences.
