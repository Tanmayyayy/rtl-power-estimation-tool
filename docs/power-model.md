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
| Selection | `$mux`, `$pmux`, `$shiftx` |
| Shift | `$shl`, `$shr`, `$sshl`, `$sshr` (a constant shift is only wiring) |
| Logic | `$and`, `$or`, `$xor`, `$xnor`, `$not`, `$reduce_*`, `$logic_*` |

Memories are turned into registers and selectors. An operand that is constant has
its own measurement, because adding 1 is much cheaper than a full adder. Anything
else, such as `$div` or a latch, is listed as unsupported and the report is marked
INCOMPLETE.

Two cases are derived, not measured:

- Multiplying by a constant is priced as the additions it needs.
- Operands of different widths in a multiplier use the square root of their product.

## Comparison with OpenSTA

From `calibration/compare.py`, at 100 MHz and 1.8 V. The reference is the same design
mapped to SKY130 and simulated. A positive difference means the estimate is higher.
"One number" is given the average activity from that simulation, so this tests the
energy model and not a guessed activity. "Testbench" runs the same testbench itself.

| Design | Input toggle rate | Average activity | OpenSTA (uW) | One number (uW) | Difference | Testbench (uW) | Difference |
| --- | --- | --- | --- | --- | --- | --- | --- |
| counter | none | 0.20 | 55.4 | 55.3 | 0% | 59.3 | +7% |
| alu | 0.5 | 0.50 | 146.8 | 213.0 | +45% | 183.0 | +25% |
| alu | 0.2 | 0.20 | 82.0 | 102.9 | +25% | 92.0 | +12% |
| fsm | 0.5 | 0.30 | 51.7 | 69.1 | +34% | 63.6 | +23% |
| fsm | 0.2 | 0.26 | 50.0 | 64.0 | +28% | 60.3 | +20% |
| fifo | 0.5 | 0.11 | 454.2 | 419.4 | -8% | 467.6 | +3% |
| fifo | 0.2 | 0.07 | 420.8 | 386.2 | -8% | 420.4 | 0% |
| multiplier | 0.5 | 0.49 | 525.3 | 519.7 | -1% | 522.7 | 0% |
| multiplier | 0.2 | 0.26 | 397.7 | 426.1 | +7% | 391.7 | -2% |

- The testbench is closer in most cases, because activity really does differ from
  cell to cell.
- The ALU and FSM stay high, probably because the model charges for each operation
  separately, while synthesis shares gates between them.
- Close results can include errors that cancel. The counter looks exact with one
  number, but is 7% high once every cell has its own activity.
- The reference also leaves out wires, clock buffers and glitches. It is not a
  measurement of a real chip.
- Five small designs do not prove an accuracy figure.

## Limits

- The energies were measured with random, unrelated data. Real data can differ, even
  when a testbench supplies the activity.
- VDD scaling is a formula. Temperature and process are fixed at 25 C and typical.
- **Short-circuit energy is included**, because the library combines it with internal
  energy. A separate figure would need another source of data.
- **Leakage is not included.** The library has leakage values for each cell, so it can
  be added later as another category.
