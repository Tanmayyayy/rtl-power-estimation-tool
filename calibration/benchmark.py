#!/usr/bin/env python3
"""Compare the cost of an estimate with the cost of full synthesis, as designs grow.

    calibration/benchmark.py                 every design (about 20 minutes)
    calibration/benchmark.py aes picorv32    only these
    calibration/benchmark.py --no-power ...  only time and memory
    calibration/benchmark.py --no-time ...   only the power results

Estimate:  rtlpower with one activity number.
Reference: Yosys synthesis to SKY130 cells, then OpenSTA with one activity number.
Neither side simulates anything while it is timed. The power columns come from a
separate run, in which the reference is simulated as in compare.py.

The open-source designs are downloaded at fixed versions and are not part of this
repository. All have permissive licences: PicoRV32 is ISC; AES, SHA-512 and ChaCha by
secworks are BSD 2-clause; the FFT (r22sdf) is MIT; the pipelined AES (tiny_aes) and
biRISC-V are Apache 2.0.
"""
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass

import measure as m

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
RTLPOWER = os.path.join(ROOT, "rtlpower")
CACHE = os.path.expanduser("~/.cache/rtlpower-benchmark")
SOURCES = {
    "picorv32": ("https://github.com/YosysHQ/picorv32", "ef203c2b0a3fb793280f5114941416c425c5b461"),
    "aes": ("https://github.com/secworks/aes", "953247a75a0cc63de0c77fd3c51d85b0fe81e924"),
    "sha512": ("https://github.com/secworks/sha512", "24b048915205a86a1900084c277a87c4eaa7290d"),
    "chacha": ("https://github.com/secworks/chacha", "c853bb38937b4f4616ea9ca9a8667617aa3de065"),
    "fft128": ("https://github.com/nanamake/r22sdf", "f7dca6e548e1370b69a09382d30609ee14ba4a57"),
    "aes_pipelined": ("https://github.com/freecores/tiny_aes", "faf2afb2bcb6c3247c00d6bd7129b31b4fff91fb"),
    "biriscv": ("https://github.com/ultraembedded/biriscv", "6af9c4be5a0807d368eaad5e49af52322e31d073"),
}
ORDER = ["counter", "fifo", "dsp", "picorv32", "chacha", "aes", "sha512", "fft128", "biriscv", "aes_pipelined",
         "dsp_x4", "dsp_x16", "dsp_x64"]
DSP = ["dsp", "fifo", "mac", "multiplier", "alu"]


@dataclass
class Design:
    files: list
    top: str
    wrapper: str            # a module called top, with inputs, `clk` and the output y
    inputs: dict            # {name: width}, without the clock
    output: int             # width of y
    vectors: list = None    # one {input: value} for each cycle, or
    testbench: str = None   # a testbench that also plays the part of the memory
    clock: str = "clk"      # the clock's name inside the design
    include: str = None
    cycles: int = 1000      # measured cycles
    settle: int = 2         # cycles before measuring starts


def fetch(name):
    """Download a design once and return its folder."""
    url, commit = SOURCES[name]
    folder = os.path.join(CACHE, name)
    if not os.path.isdir(folder):
        m.run(["git", "clone", "-q", url, folder], "/")
    m.run(["git", "checkout", "-q", commit], folder)
    return folder


def dsp_chain(n):
    """n copies of dsp; each one gets its samples and gains from the copy before it."""
    return f"""module dsp_x{n}(input clk, rst, write, input [7:0] din, gain0, gain1, input [2:0] op, output [19:0] y);
wire [19:0] link [0:{n}];
assign link[0] = {{4'd0, gain0, din}};
assign y = link[{n}];
genvar i;
generate for (i = 0; i < {n}; i = i + 1) begin : g
  dsp u(.clk(clk), .rst(rst), .write(write), .din(link[i][7:0]), .gain0(link[i][15:8]),
        .gain1(gain1 ^ link[i][19:12]), .op(op), .result(link[i+1]), .full());
end endgenerate
endmodule
"""


def registers(design, setup, block, start, busy):
    """Vectors for a core that is driven through 32-bit registers.

    Write the `setup` registers once. Then, again and again, write random data to the
    `block` registers and the last of `start` to the control register, and wait.
    """
    rnd = random.Random(1)
    idle = {"reset_n": 1, "cs": 0, "we": 0, "address": 9, "write_data": 0}
    out = [{**idle, "reset_n": 0}] * 2
    first = [(a, rnd.getrandbits(32) if v is None else v) for a, v in setup]
    while len(out) < design.cycles + 2:
        command = start[0] if first else start[-1]
        writes = first + [(a, rnd.getrandbits(32)) for a in block] + [(8, command)]
        out += [{**idle, "cs": 1, "we": 1, "address": a, "write_data": v} for a, v in writes] + [idle] * busy
        first = []
    return out[:design.cycles + 2]


def random_vectors(design, random_in, held, reset=8):
    """Random data at a toggle rate of 0.5. `held` is {name: (while resetting, afterwards)}.

    Unknown values must leave every pipeline stage before the reset ends.
    """
    vectors = m.toggling(random_in, 0.5, design.cycles + design.settle - 2)
    for i, v in enumerate(vectors):
        v.update({h: values[i >= reset] for h, values in held.items()})
    return vectors


REGISTER_BUS = {"reset_n": 1, "cs": 1, "we": 1, "address": 8, "write_data": 32}


def design(name, work):
    """Describe one design: its files, and how to drive it."""
    def own(*names):
        return [os.path.join(ROOT, "designs", f"{n}.v") for n in names]

    def downloaded(*folder, names=None):
        path = os.path.join(fetch(name), *folder)
        return [os.path.join(path, f) for f in names or sorted(f for f in os.listdir(path) if f.endswith(".v"))]

    def simple(files, random_in, held, output, top=name, **more):
        """A design whose ports connect straight to the wrapper."""
        (o, width), = output.items()
        inputs = {**random_in, **{h: 1 for h in held}}
        d = Design(files, top, "", inputs, width, **more)
        d.wrapper = (f"module top(input clk, {', '.join(f'input [{w - 1}:0] {p}' for p, w in inputs.items())}, "
                     f"output [{width - 1}:0] y);\n{top} dut(.{d.clock}(clk), "
                     + ", ".join(f".{p}({p})" for p in inputs) + f", .{o}(y));\nendmodule\n")
        d.vectors = random_vectors(d, random_in, held)
        return d

    def on_bus(files, setup, block, start, busy, address="address"):
        """One of the secworks cores, which share the same register interface."""
        d = Design(files, name, (
            "module top(input clk, reset_n, cs, we, input [7:0] address, input [31:0] write_data, output [31:0] y);\n"
            f"{name} dut(.clk(clk), .reset_n(reset_n), .cs(cs), .we(we), .{address}(address), "
            ".write_data(write_data), .read_data(y));\nendmodule\n"), REGISTER_BUS, 32)
        d.vectors = registers(d, setup, block, start, busy)
        return d

    if name == "counter":
        return simple(own(name), {}, {"rst": (1, 0), "en": (1, 1)}, {"count": 8})
    if name == "fifo":
        return simple(own(name), {"write": 1, "read": 1, "din": 8}, {"rst": (1, 0)}, {"dout": 8})
    dsp_in = {"write": 1, "din": 8, "gain0": 8, "gain1": 8, "op": 3}
    if name == "dsp":
        return simple(own(*DSP), dsp_in, {"rst": (1, 0)}, {"result": 20})
    if name.startswith("dsp_x"):
        path = os.path.join(work, f"{name}.v")
        with open(path, "w") as f:
            f.write(dsp_chain(int(name[5:])))
        return simple([path, *own(*DSP)], dsp_in, {"rst": (1, 0)}, {"y": 20},
                      cycles={"dsp_x16": 500, "dsp_x64": 150}.get(name, 1000))
    if name == "picorv32":
        return Design(downloaded(names=["picorv32.v"]), name, PICORV32_TOP,
                      {"resetn": 1, "mem_ready": 1, "mem_rdata": 32}, 102, testbench=PICORV32_TB)
    if name == "biriscv":
        skip = ("biriscv_defs.v", "biriscv_trace_sim.v", "biriscv_xilinx_2r1w.v")
        files = [f for f in downloaded("src", "core") if os.path.basename(f) not in skip]
        return Design(files, "riscv_core", BIRISCV_TOP, {"reset": 1, "i_valid": 1, "inst": 64, "d_ack": 1,
                      "d_tag": 11, "rdata": 32}, 145, testbench=BIRISCV_TB, clock="clk_i",
                      include=os.path.dirname(files[0]), cycles=500)
    if name == "aes":           # a 128-bit key, then one block after another
        return on_bus(downloaded("src", "rtl"), [(0x10 + i, None) for i in range(4)] + [(0x0a, 1), (8, 1)],
                      range(0x20, 0x24), [2], 60)
    if name == "sha512":        # one long message
        return on_bus(downloaded("src", "rtl"), [], range(0x10, 0x30), [0x0d, 0x0e], 90)
    if name == "chacha":        # a 256-bit key and 20 rounds
        return on_bus(downloaded("src", "rtl"), [(0x10 + i, None) for i in range(8)]
                      + [(0x20, None), (0x21, None), (0x0a, 1), (0x0b, 20)],
                      range(0x40, 0x50), [1, 2], 30, address="addr")
    if name == "fft128":        # its delay lines have no reset, so they are filled first
        parts = ["FFT128", "SdfUnit", "SdfUnit2", "Butterfly", "DelayBuffer", "Multiply", "Twiddle128"]
        return simple(downloaded("verilog", names=[f"{p}.v" for p in parts]), {"di_re": 16, "di_im": 16},
                      {"reset": (1, 0), "di_en": (0, 1)}, {"do_re": 16}, top="FFT", clock="clock",
                      settle=400, cycles=1000)
    if name == "aes_pipelined":     # a new block and key in every cycle
        return simple(downloaded("rtl", names=["aes_128.v", "round.v", "table.v"]), {"state": 128, "key": 128}, {},
                      {"out": 128}, top="aes_128", settle=30, cycles=150)
    raise SystemExit(f"unknown design '{name}' (known: {', '.join(ORDER)})")


def timed(command, cwd):
    """Run a command; return (elapsed seconds, peak memory in MB of its largest process).

    GNU time starts the command, because a child of this script would report this
    script's own memory as its minimum.
    """
    start = time.perf_counter()
    m.run(["/usr/bin/time", "-f", "%M", "-o", "memory.txt", *command], cwd)
    seconds = time.perf_counter() - start
    with open(os.path.join(cwd, "memory.txt")) as f:
        return seconds, int(f.read()) / 1024


def estimator(design):
    return [RTLPOWER, "--top", design.top, "--freq", "100", *(["-I", design.include] if design.include else [])]


def cost(work, name, design):
    """Median time and peak memory of the estimate, the synthesis and OpenSTA."""
    d = os.path.join(work, f"time_{name}")
    os.makedirs(d, exist_ok=True)
    include = f"-I{design.include} " if design.include else ""
    with open(f"{d}/synth.ys", "w") as f:
        f.write("".join(f'read_verilog -sv {include}"{p}"\n' for p in design.files)
                + f"synth -flatten -top {design.top}\ndfflibmap -liberty ../synth.lib\nabc -liberty ../synth.lib\n"
                "opt_clean -purge\nwrite_verilog -noattr netlist.v\ntee -q -o cells.txt stat\n")
    with open(f"{d}/power.tcl", "w") as f:
        f.write(f"read_liberty {{{m.LIBERTY}}}\nread_verilog netlist.v\nlink_design {design.top}\n"
                f"create_clock -name c -period {m.PERIOD_NS} [get_ports {design.clock}]\n"
                "set_input_delay 0 -clock c [all_inputs]\n"
                "set_power_activity -input -activity 0.2\nreport_power\nexit\n")
    commands = {"estimate": [*estimator(design), "--activity", "0.2", "--", *design.files],
                "synthesis": ["yosys", "-q", "-s", "synth.ys"],
                "opensta": ["sta", "-exit", "power.tcl"]}
    out = {}
    for step, command in commands.items():
        runs = [timed(command, d)]
        while len(runs) < 3 and runs[0][0] < 60:
            runs.append(timed(command, d))
        out[step] = (statistics.median(r[0] for r in runs), max(r[1] for r in runs))
    with open(f"{d}/cells.txt") as f:
        cells = int(f.read().split("Number of cells:")[-1].split()[0])
    return cells, out


PICORV32_TOP = """module top(input clk, input resetn, mem_ready, input [31:0] mem_rdata,
  output [101:0] y);
picorv32 dut(.clk(clk), .resetn(resetn), .mem_ready(mem_ready), .mem_rdata(mem_rdata),
  .pcpi_wr(1'b0), .pcpi_rd(32'd0), .pcpi_wait(1'b0), .pcpi_ready(1'b0), .irq(32'd0),
  .trap(y[101]), .mem_valid(y[100]), .mem_wstrb(y[99:96]), .mem_addr(y[95:64]), .mem_wdata(y[63:32]));
assign y[31:0] = 0;
endmodule
"""
# A small loop that loads, adds, xors, shifts, compares and stores.
PROGRAM = """initial begin
  for (i = 0; i < 256; i = i + 1) memory[i] = 0;
  memory[0] = 32'h3fc00093; // li   x1, 1020
  memory[1] = 32'h12345237; // lui  x4, 0x12345
  memory[2] = 32'h0000a103; // loop: lw x2, 0(x1)
  memory[3] = 32'h00110113; // addi x2, x2, 1
  memory[4] = 32'h0020a023; // sw   x2, 0(x1)
  memory[5] = 32'h002241b3; // xor  x3, x4, x2
  memory[6] = 32'h00d19213; // slli x4, x3, 13
  memory[7] = 32'h0041c233; // xor  x4, x3, x4
  memory[8] = 32'hfe0114e3; // bnez x2, loop
end"""
PICORV32_TB = """`timescale 1ns/1ps
module tb;
reg clk = 0, resetn = 0, mem_ready = 0; reg [31:0] mem_rdata = 0; wire [101:0] y;
reg [31:0] memory [0:255]; integer i;
always #5 clk = ~clk;
top u(.clk(clk), .resetn(resetn), .mem_ready(mem_ready), .mem_rdata(mem_rdata), .y(y));
PROGRAM
always @(negedge clk) begin
  mem_ready <= 0;
  if (y[100] && !mem_ready) begin
    mem_ready <= 1; mem_rdata <= memory[y[73:66]];
    if (y[96]) memory[y[73:66]] <= y[63:32];
  end
end
initial begin
  repeat (20) @(negedge clk); resetn = 1;
  #1 $dumpfile("ref.vcd"); $dumpvars(0, u);
  repeat (CYCLES) @(negedge clk);
  if (y[101] !== 0 || memory[255] < 5) $fatal(1, "the program did not run");
  $finish;
end
endmodule
""".replace("PROGRAM", PROGRAM)


BIRISCV_TOP = """module top(input clk, input reset, i_valid, input [63:0] inst, input d_ack, input [10:0] d_tag,
  input [31:0] rdata, output [144:0] y);
riscv_core dut(.clk_i(clk), .rst_i(reset), .mem_d_data_rd_i(rdata), .mem_d_accept_i(1'b1), .mem_d_ack_i(d_ack),
  .mem_d_error_i(1'b0), .mem_d_resp_tag_i(d_tag), .mem_i_accept_i(1'b1), .mem_i_valid_i(i_valid),
  .mem_i_error_i(1'b0), .mem_i_inst_i(inst), .intr_i(1'b0), .reset_vector_i(32'd0), .cpu_id_i(32'd0),
  .mem_i_rd_o(y[0]), .mem_i_pc_o(y[32:1]), .mem_d_rd_o(y[33]), .mem_d_wr_o(y[37:34]), .mem_d_addr_o(y[69:38]),
  .mem_d_data_wr_o(y[101:70]), .mem_d_req_tag_o(y[112:102]));
assign y[144:113] = 0;
endmodule
"""
BIRISCV_TB = """`timescale 1ns/1ps
module tb;
reg clk = 0, reset = 1, i_valid = 0, d_ack = 0; reg [63:0] inst = 0; reg [10:0] d_tag = 0; reg [31:0] rdata = 0;
wire [144:0] y; reg [31:0] memory [0:255]; integer i;
always #5 clk = ~clk;
top u(.clk(clk), .reset(reset), .i_valid(i_valid), .inst(inst), .d_ack(d_ack), .d_tag(d_tag), .rdata(rdata), .y(y));
PROGRAM
// The memory reads each request just before a clock edge and answers just after it.
reg i_now = 0, d_now = 0; reg [6:0] i_at = 0; reg [7:0] d_at = 0; reg [10:0] tag = 0;
always @(negedge clk) begin
  #4 i_now = y[0] === 1; i_at = y[10:4]; d_now = y[33] === 1 || (|y[37:34]) === 1; d_at = y[47:40]; tag = y[112:102];
  if (y[34] === 1) memory[d_at] = y[101:70];
  #2 i_valid = i_now; inst = {memory[{i_at, 1'b1}], memory[{i_at, 1'b0}]};
  d_ack = d_now; d_tag = tag; rdata = memory[d_at];
end
initial begin
  repeat (20) @(negedge clk); reset = 0;
  #1 $dumpfile("ref.vcd"); $dumpvars(0, u);
  repeat (CYCLES) @(negedge clk);
  if (memory[255] < 5 || ^memory[255] === 1'bx) $fatal(1, "the program did not run");
  $finish;
end
endmodule
""".replace("PROGRAM", PROGRAM)


def power(work, caps, name, design):
    """Return (average activity, OpenSTA uW, one-number uW, testbench uW) at 100 MHz."""
    source = ""
    for path in design.files:
        with open(path) as f:
            source += f.read() + "\n"
    folder = f"{work}/power_{name}"
    os.makedirs(folder)
    if design.include:
        for file in os.listdir(design.include):
            shutil.copy(os.path.join(design.include, file), folder)
    d = m.synthesise(work, f"power_{name}", source + design.wrapper, caps)
    if design.testbench:
        with open(f"{d}/ref_tb.v", "w") as f:
            f.write(design.testbench.replace("CYCLES", str(design.cycles)))
        m.run(["iverilog", "-g2012", "-DFUNCTIONAL", "-DUNIT_DELAY=", "-o", "ref.out",
               f"{m.CELL_MODELS}/primitives.v", f"{m.CELL_MODELS}/{m.LIBRARY}.v", "netlist.v", "ref_tb.v"], d)
        m.run(["vvp", "ref.out"], d)
    else:
        m.simulate(d, "ref", design.inputs, design.output, design.vectors, "clk", design.settle)
    ref = m.energy(d, "ref", design.cycles, caps, "clk")
    os.remove(f"{d}/ref.vcd")
    bits = [n for p, t in ref["toggles"].items() if p in design.inputs for n in t]
    bits += [n for (_, pin), n in ref["pin_toggles"].items() if pin == "Q"]
    alpha = sum(bits) / len(bits) / design.cycles
    with open(f"{d}/ref_tb.v") as f:
        testbench = f.read() + "\n" + design.wrapper
    with open(f"{d}/estimate_tb.v", "w") as f:
        f.write(testbench)
    results = []
    for how in (["--activity", f"{alpha:.4f}"], ["--testbench", f"{d}/estimate_tb.v"]):
        r = subprocess.run([*estimator(design), *how, "--out", f"{d}/estimate", "--", *design.files],
                           capture_output=True, text=True)
        if r.returncode not in (0, 3):
            raise RuntimeError(f"rtlpower failed on {name}:\n{r.stdout[-1500:]}{r.stderr[-1500:]}")
        with open(f"{d}/estimate/report.json") as f:
            report = json.load(f)
        for warning in [*report["warnings"], *(f"not counted: {t}" for t in report["unsupported_cells"])]:
            print(f"{name}: {warning}", file=sys.stderr, flush=True)
        results.append(report["dynamic_power_w"] * 1e6)
    return alpha, ref["total"] * 0.1, *results


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("--")] or ORDER
    timing = [] if "--no-time" in sys.argv else names
    powering = [] if "--no-power" in sys.argv else names
    with tempfile.TemporaryDirectory(prefix="rtlpower-bench-") as work:
        caps = m.prepare(work)
        if timing:
            print("| Design | SKY130 cells | Estimate | Synthesis + OpenSTA | Times faster | Memory, estimate "
                  "| Memory, reference |\n| --- | --- | --- | --- | --- | --- | --- |", flush=True)
        for name in timing:
            cells, c = cost(work, name, design(name, work))
            reference = c["synthesis"][0] + c["opensta"][0]
            print(f"| {name} | {cells:,} | {c['estimate'][0]:.1f} s | {c['synthesis'][0]:.1f} + {c['opensta'][0]:.1f} s "
                  f"| {reference / c['estimate'][0]:.1f} | {c['estimate'][1]:.0f} MB "
                  f"| {max(c['synthesis'][1], c['opensta'][1]):.0f} MB |", flush=True)
        if powering:
            print("\n| Design | Average activity | OpenSTA (uW) | One number (uW) | Difference | Testbench (uW) "
                  "| Difference |\n| --- | --- | --- | --- | --- | --- | --- |", flush=True)
        for name in powering:
            alpha, ref, *estimates = power(work, caps, name, design(name, work))
            print(f"| {name} | {alpha:.3f} | {ref:.0f} | "
                  + " | ".join(f"{e:.0f} | {100 * (e / ref - 1):+.0f}%" for e in estimates) + " |", flush=True)


if __name__ == "__main__":
    main()
