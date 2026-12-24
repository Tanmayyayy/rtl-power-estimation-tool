# Power model

    P = f x (VDD / 1.8)^2 x [ register bits x E_clk + sum of E_cell(size, activity) ]

- **E_clk** is the energy a flip-flop bit uses every clock cycle, even when its
  data does not change: 45.6 fJ, or 46.3 fJ with an asynchronous reset.
- **E_cell** is the energy of one generic Yosys cell in a clock cycle. It depends on
  its operand width and on the activity.
- **Activity** is the chance that an input bit changes in a clock cycle. Both 0 to 1
  and 1 to 0 count, so random data is 0.5. The clock is not part of it.

## Two ways to give the activity

- **One number** (`--activity`): every cell uses the same value. It needs no
  simulation, so it is the quick option.
- **Your testbench** (`--testbench`): the tool simulates the generic netlist with
  your testbench and counts how often every net changes. Each cell then uses the
  average activity of its own inputs, and each register uses its own clock. The
  netlist is simulated instead of the RTL because the nets between generic cells do
  not exist in the RTL. The whole simulation is counted, including the reset.

## Designs made of several modules

Yosys replaces every instance with its contents before the estimate, so a module that
is used twice is counted twice, with the parameters of each copy. Registers or logic
that do exactly the same thing in two copies are kept once, as in real synthesis.

A top module is one that no other module uses. If the files hold several, they are
separate designs. Each gets its own estimate, because the tool cannot know whether
they would share a chip, a clock or an activity.

## Where the energies come from

`calibration/calibrate.py` measures them once and writes
`engine/data/sky130_hd_tt_025C_1v80.json`. For each operator, at several widths and
activities, it maps a small block to SKY130 with Yosys, simulates it with 2,000
random inputs, and gets its energy from OpenSTA.

The estimator interpolates between the measured points. No energy is typed in by
hand or adjusted to make a design match.

Each block pays for charging its own input pins, and its outputs are unloaded, so a
connection between two blocks is counted once. In the SKY130 library, half of the
load energy is added to the rising value and subtracted from the falling one. Adding
both leaves only the cell's internal energy.

## How cells are classified

`engine/classify.py` holds the full list.

| Category | Yosys cells |
| --- | --- |
| Registers | `$dff`, `$adff` (enables and synchronous resets appear as `$mux`) |
| Arithmetic | `$add`, `$sub`, `$neg` |
| Multiplication | `$mul` |
| Comparison | `$lt`, `$le`, `$gt`, `$ge`, `$eq`, `$ne`, `$eqx`, `$nex` |
| Selection | `$mux`, `$pmux`, `$shiftx`, decoders (`1 << n`), and tables with fixed contents (`$mem_v2`) |
| Shift | `$shl`, `$shr`, `$sshl`, `$sshr` (a constant shift is only wiring) |
| Logic | `$and`, `$or`, `$xor`, `$xnor`, `$not`, `$reduce_*`, `$logic_*` |

Memories are turned into registers and selectors. A table with fixed contents, such as
the S-box of an encryption core, is kept whole and has its own measurement, made with
random contents. A table with a regular pattern would need less. An operand that is
constant has its own measurement, because adding 1 is much cheaper than a full adder.
Anything else, such as `$div` or a latch, is listed as unsupported and the report is marked
INCOMPLETE.

Some cases are derived from the measured blocks:

- Multiplying by a constant is priced as the additions it needs.
- A multiplier adds up one-bit products. Its size is the square root of how many it needs,
  which covers operands of different widths and results that keep only the lower bits.
- A shift is a row of selection stages. When the input or the output is narrow, only the
  bits that each stage really selects are counted.

## Comparison with OpenSTA

From `calibration/compare.py`, at 100 MHz and 1.8 V. The reference is the same design
mapped to SKY130 and simulated. A positive difference means the estimate is higher.
"One number" is given the average activity from that simulation, so this tests the
energy model and not a guessed activity. "Testbench" runs the same testbench itself.

| Design | Input toggle rate | Average activity | OpenSTA (uW) | One number (uW) | Difference | Testbench (uW) | Difference |
| --- | --- | --- | --- | --- | --- | --- | --- |
| counter | none | 0.20 | 55.3 | 55.3 | 0% | 59.3 | +7% |
| alu | 0.5 | 0.50 | 146.8 | 213.0 | +45% | 183.0 | +25% |
| alu | 0.2 | 0.20 | 82.0 | 102.9 | +25% | 92.0 | +12% |
| fsm | 0.5 | 0.30 | 51.7 | 69.1 | +33% | 63.6 | +23% |
| fsm | 0.2 | 0.25 | 50.0 | 63.9 | +28% | 60.2 | +20% |
| fifo | 0.5 | 0.11 | 454.1 | 419.3 | -8% | 467.6 | +3% |
| fifo | 0.2 | 0.07 | 421.0 | 386.1 | -8% | 420.3 | 0% |
| multiplier | 0.5 | 0.49 | 525.3 | 519.7 | -1% | 522.7 | 0% |
| multiplier | 0.2 | 0.26 | 397.7 | 426.1 | +7% | 391.7 | -2% |
| two_counters | none | 0.15 | 143.9 | 152.8 | +6% | 155.4 | +8% |
| mac | 0.5 | 0.45 | 756.0 | 759.9 | +1% | 766.8 | +1% |
| mac | 0.2 | 0.30 | 623.2 | 653.8 | +5% | 629.3 | +1% |
| dsp | 0.5 | 0.26 | 1882.9 | 2171.2 | +15% | 2148.1 | +14% |
| dsp | 0.2 | 0.17 | 1621.4 | 1791.3 | +10% | 1860.9 | +15% |

- The testbench is closer in most cases, because activity really does differ from
  cell to cell.
- The ALU and FSM stay high, probably because the model charges for each operation
  separately, while synthesis shares gates between them.
- Close results can include errors that cancel. The counter looks exact with one
  number, but is 7% high once every cell has its own activity.
- The reference also leaves out wires, clock buffers and glitches. It is not a
  measurement of a real chip.
- The last three designs are built from other modules (`dsp` has three levels). Their
  errors are in the same range as those of the single modules.
- These are small designs. The next section has larger ones.

## Bigger designs: cost and accuracy

From `calibration/benchmark.py`, on the project VM (6 cores of an i5-1240P). The estimate
uses one activity number. The reference is Yosys synthesis to SKY130 plus a power report
from OpenSTA, also with one activity number. Neither simulates anything while it is
timed. `dsp_xN` is a chain of N copies of `dsp`.

Seven designs are open source. The script downloads them at fixed versions, and they are
not part of this repository:

| Design | What it is | Licence |
| --- | --- | --- |
| [picorv32](https://github.com/YosysHQ/picorv32) | Small RISC-V processor | ISC |
| [biriscv](https://github.com/ultraembedded/biriscv) | RISC-V processor that can start two instructions per cycle | Apache 2.0 |
| [aes](https://github.com/secworks/aes) | AES encryption, a few steps per cycle | BSD 2-clause |
| [aes_pipelined](https://github.com/freecores/tiny_aes) | AES encryption, a new block every cycle | Apache 2.0 |
| [chacha](https://github.com/secworks/chacha) | ChaCha stream cipher | BSD 2-clause |
| [sha512](https://github.com/secworks/sha512) | SHA-512 hash | BSD 2-clause |
| [fft128](https://github.com/nanamake/r22sdf) | 128-point Fourier transform | MIT |

Time and memory:

| Design | SKY130 cells | Estimate | Synthesis + OpenSTA | Times faster | Memory, estimate | Memory, reference |
| --- | --- | --- | --- | --- | --- | --- |
| counter | 29 | 0.1 s | 0.4 + 0.4 s | 6.6 | 13 MB | 28 MB |
| fifo | 207 | 0.2 s | 0.5 + 0.3 s | 4.8 | 14 MB | 29 MB |
| dsp | 1,469 | 0.2 s | 1.4 + 0.4 s | 9.7 | 14 MB | 32 MB |
| dsp_x4 | 5,824 | 0.3 s | 4.9 + 0.6 s | 17.2 | 20 MB | 75 MB |
| picorv32 | 6,444 | 1.7 s | 8.5 + 0.7 s | 5.3 | 33 MB | 64 MB |
| chacha | 12,506 | 2.1 s | 13.0 + 1.0 s | 6.7 | 81 MB | 153 MB |
| aes | 15,500 | 6.1 s | 60.3 + 1.3 s | 10.1 | 95 MB | 1837 MB |
| sha512 | 18,255 | 1.1 s | 18.8 + 1.4 s | 17.7 | 35 MB | 174 MB |
| dsp_x16 | 23,294 | 1.0 s | 20.1 + 1.9 s | 21.2 | 42 MB | 277 MB |
| fft128 | 24,251 | 1.1 s | 20.8 + 1.8 s | 20.9 | 38 MB | 208 MB |
| biriscv | 50,767 | 9.9 s | 137.3 + 3.6 s | 14.2 | 204 MB | 546 MB |
| aes_pipelined | 92,752 | 1.3 s | 144.8 + 5.5 s | 114.4 | 51 MB | 741 MB |
| dsp_x64 | 92,926 | 4.1 s | 82.1 + 6.2 s | 21.5 | 132 MB | 1025 MB |

The power of the same designs at 100 MHz, compared as in the section above:

| Design | Average activity | OpenSTA (uW) | One number (uW) | Difference | Testbench (uW) | Difference |
| --- | --- | --- | --- | --- | --- | --- |
| counter | 0.198 | 55 | 55 | 0% | 59 | +7% |
| fifo | 0.110 | 453 | 419 | -8% | 468 | +3% |
| dsp | 0.256 | 1881 | 2172 | +16% | 2146 | +14% |
| dsp_x4 | 0.204 | 7071 | 7843 | +11% | 8146 | +15% |
| picorv32 | 0.020 | 8413 | 8813 | +5% | 9412 | +12% |
| chacha | 0.066 | 14720 | 12747 | -13% | 15953 | +8% |
| aes | 0.009 | 18074 | 14449 | -20% | 17946 | -1% |
| sha512 | 0.120 | 25826 | 26239 | +2% | 27714 | +7% |
| dsp_x16 | 0.192 | 27497 | 30566 | +11% | 32397 | +18% |
| fft128 | 0.496 | 35894 | 52030 | +45% | 43647 | +22% |
| biriscv | 0.020 | 36032 | 37849 | +5% | 41228 | +14% |
| aes_pipelined | 0.499 | 154145 | 221613 | +44% | 213748 | +39% |
| dsp_x64 | 0.182 | 108524 | 119515 | +10% | 127086 | +17% |

**Speed**

- The estimate was 5 to 114 times faster and used less memory on every design. The 114 is
  one unusual case, the pipelined AES. The others are between 5 and 22 times.
- How much faster depends on the kind of design as well as its size. PicoRV32 gained
  little. Most of the estimate's time is Yosys reading and simplifying the RTL. In `aes`,
  much of it is spent turning `case` and `if` statements into selectors.
- For the smallest designs the difference is under a second, so it does not matter.
- `dsp_xN` repeats one block, which suits the estimate. The open-source designs are the
  better guide.
- With a testbench, the estimate also needs a simulation, which these times leave out.

**Accuracy**

- With a testbench, 11 of the 13 designs were between 1% low and 18% high.
- The weak cases are the pipelined AES (39% high) and the FFT (22% high). Both have an
  activity near 0.5 and a lot of logic between registers. The small ALU above behaves the
  same way. The likely reason is that synthesis shares and simplifies gates that the model
  charges for separately.
- "One number" was given the average activity from a simulation. A guessed activity can
  be much further off. `aes` shows a limit of one number: its activity is very uneven, and
  the testbench removes most of the error.
- Both processors run a short loop, not a real program. In PicoRV32, 56% of the register
  bits are never written in that loop, and the report warns about it.
- biRISC-V has a multiplier and selectors that are larger than the measured blocks, so
  their energies are extrapolated. The report warns about that too.

## Leakage

Leakage is the power a design uses even when nothing switches. The report gives it
separately, and it is never added to the dynamic figure.

The SKY130 library has a leakage value for every cell, averaged over the cell's input
states. For each operator, `calibration/calibrate.py --leakage` adds up the cells in
the same mapped blocks that were used for the energies. It does this for the two
typical-process libraries at 1.80 V, 25 C and 100 C.

Leakage does not depend on frequency or activity. It is always reported at 1.8 V,
because it does not follow VDD squared and there is no typical library at another
voltage.

| Design | Temperature | OpenSTA leakage (nW) | Estimate (nW) | Difference |
| --- | --- | --- | --- | --- |
| counter | 25 C | 0.129 | 0.186 | +44% |
| counter | 100 C | 43.8 | 63.5 | +45% |
| alu | 25 C | 0.458 | 0.668 | +46% |
| alu | 100 C | 154 | 226 | +46% |
| fsm | 25 C | 0.143 | 0.289 | +102% |
| fsm | 100 C | 49.2 | 102 | +108% |
| fifo | 25 C | 1.17 | 1.59 | +36% |
| fifo | 100 C | 381 | 535 | +40% |
| multiplier | 25 C | 1.36 | 1.37 | +1% |
| multiplier | 100 C | 450 | 453 | +1% |
| two_counters | 25 C | 0.397 | 0.567 | +43% |
| two_counters | 100 C | 138 | 194 | +40% |
| mac | 25 C | 1.86 | 1.97 | +6% |
| mac | 100 C | 625 | 659 | +6% |
| dsp | 25 C | 5.97 | 7.37 | +23% |
| dsp | 100 C | 1990 | 2470 | +24% |

- For these designs, leakage at 25 C is far below a thousandth of the dynamic power
  at 100 MHz. At 100 C it is roughly 300 times larger, but still small.
- The estimate is usually high, and about double for the FSM. Leakage follows the
  number of gates, so charging separately for gates that synthesis would share counts
  in full. For the FSM, the reset measurement also includes an inverter for each
  flip-flop, which its active-low reset does not need.

## Limits

- The energies were measured with random, unrelated data. Real data can differ, even
  when a testbench supplies the activity.
- In a testbench, registers that never get a known value count as idle. The report warns
  when more than 5% of them are still unknown at the end.
- VDD scaling is a formula. Temperature and process are fixed at 25 C and typical.
- **Short-circuit energy is included**, because the library combines it with internal
  energy. A separate figure would need another source of data.
- **Leakage** covers a typical chip at two temperatures. Fast chips leak more.
