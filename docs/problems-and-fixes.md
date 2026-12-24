# Problems and fixes

What went wrong while building this tool, how it was found, and what changed. Several of
these gave numbers that looked reasonable and were wrong, so most of the lessons are about
checking.

## Setting up the tools

**Yosys was missing.** It existed only inside the OpenLane Docker image, and that image was
no longer on the machine. Ubuntu's own package was too old to use. The fix was to take
Yosys out of the pinned OpenLane image, so that the same version runs with or without
Docker. The two were compared and gave identical netlists.

**The setup needed Docker, although the tool does not.** A new user would have had to install
Docker just to get the right Yosys. A Docker image is a set of plain archives, and Yosys
with its libraries sits in 3 of the 31. The setup script now downloads only those and
checks their SHA-256. The files are identical to the ones Docker gave. It was then tested on
clean Ubuntu 22.04 and 24.04 systems with no Docker.

**Verilator could check a design but not build a simulation.** The copied version asked for
a compiler option that newer compilers reject. The setup script removes that option.

## Measuring energy correctly

Every energy in the model comes from OpenSTA, so mistakes in using it matter most. Small
circuits were checked by hand to find these.

| Symptom | Cause | Fix |
| --- | --- | --- |
| Power was tiny | The inputs were not tied to the clock, so activity was read as changes per second | Set an input delay on every input |
| An energy of 74 fJ, where a hand calculation gave 62 | Only the activity at the edges of the block was given, so OpenSTA guessed the inside | Record every signal inside the block |
| An idle register used 47.4 fJ, where the library says 45.6 | OpenSTA gives pins that never change a default activity | Set those pins to zero |
| Load energy could be counted twice | SKY130 adds half of the load energy to a rising output and subtracts it from a falling one | Always add the two together |

After these fixes, an independent calculation from the library files agreed within about 5%.

## Gaps in the model

**Constant inputs are cheaper.** Adding 1 needs far less logic than adding two variable
numbers. Operations with a constant now have their own measurements.

**The ALU reads high.** The model charges for each operation separately, while synthesis
shares gates between them. Merging adders that are never needed at the same time helped,
but the ALU is still one of the weakest results. This is a real limit of stopping before
gates exist.

**Memories created registers that do not exist.** The FIFO first showed more registers than
the design has. Collecting each memory before turning it into registers fixed it.

**Lookup tables cost nothing.** The AES core showed this. Its S-boxes are tables with fixed
contents, and the model saw no changing data inputs, so it charged zero and gave no warning.
They now have measured energies.

**Decoders cost almost nothing, and narrow results cost too much.** The biRISC-V processor led
to these. Each case was measured alone before and after the fix:

| Operation | Error before | Error after |
| --- | --- | --- |
| One-hot decoder, `1 << n`, 32 outputs | -97% | +3% |
| 16 x 16 multiplier that keeps 16 bits | +107% | +5% |
| 8-bit value shifted inside 32 bits | -68% | 0% |
| 8 bits selected by a 64-bit shift | +66% | +7% |

These figures are at an activity of 0.25. The rules count the bits the hardware really
builds. They were not adjusted to make a whole design match.

## Mistakes in our own tests

**A reset that was too short made a result look better than it was.** `dsp` was first
published as 8% to 13% high. When copies of it were chained together, average activity fell
from 0.19 to 0.014, which random data should not do. The reset was too short, so unknown
values stayed in the registers and counted as idle. With a longer reset, `dsp` was 10% to 15%
high, and the published numbers were corrected. The tests now stop if an output is unknown,
and the tool warns when a user's testbench has the same problem.

**The test memory for biRISC-V answered too early.** The processor stopped after a few
instructions. The test checks that the program really ran, so no wrong number was recorded.
The fault was in the test's memory, not in the processor.

**A missing signal looked like an idle one.** Some signal names did not match between the
netlist and the simulation, and their activity silently became zero. A missing signal is now
an error.

## Bugs in the command and the window

- **Include folders (`-I`) never worked**, because Yosys does not accept a quoted path
  there. It was found only when a real design needed one. There is now a test for it, with
  spaces in the path.
- **Only the first of several designs was estimated**, without saying so. Each separate
  design now gets its own result.
- **The estimate did some work twice.** Checking which modules exist repeated one of the
  slowest steps. The AES estimate went from 10 s to 6 s once that was removed.
- **A heading covered the results table** in the window. The tests had passed, and a
  screenshot showed it.

## Final test results

Everything was run again on the finished code, from a fresh copy of the repository.

| Check | Result |
| --- | --- |
| Automated tests | All 37 pass |
| Install on clean Ubuntu 22.04 and 24.04, without Docker | The command, the window and the tests work |
| Speed against synthesis plus OpenSTA, 13 designs | 5 to 114 times faster, and 5 to 22 without the one extreme case |
| Dynamic power with a testbench, 18 designs | 2% low to 39% high |
| Dynamic power with one activity number, 18 designs | 20% low to 45% high |
| Leakage, 8 designs | 1% high to about double |

The new designs widened the range. Before them, the worst result with a testbench was 25%
high. The pipelined AES is 39% high, and that is still not solved. Every result is in
[power-model.md](power-model.md).

## What this taught us

1. Check a new measurement by hand on the smallest possible circuit.
2. Do not trust zero. An idle signal and a missing one look the same.
3. Test on designs that other people wrote. PicoRV32, AES and biRISC-V found problems that
   the small examples never would.
4. Correct a published number as soon as it turns out to be wrong.
