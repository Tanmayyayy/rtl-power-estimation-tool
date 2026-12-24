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

The two real designs are downloaded at a fixed version and are not part of this
repository: PicoRV32 (ISC licence) and secworks AES (BSD 2-clause licence).
"""
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time

import measure as m

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
RTLPOWER = os.path.join(ROOT, "rtlpower")
CACHE = os.path.expanduser("~/.cache/rtlpower-benchmark")
SOURCES = {
    "picorv32": ("https://github.com/YosysHQ/picorv32", "ef203c2b0a3fb793280f5114941416c425c5b461"),
    "aes": ("https://github.com/secworks/aes", "953247a75a0cc63de0c77fd3c51d85b0fe81e924"),
}
ORDER = ["counter", "fifo", "dsp", "picorv32", "aes", "dsp_x4", "dsp_x16", "dsp_x64"]
DSP = ["dsp", "fifo", "mac", "multiplier", "alu"]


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


def aes_vectors(cycles):
    """Write a 128-bit key, then encrypt random blocks one after another."""
    rnd = random.Random(1)
    write = [(0x10 + i, rnd.getrandbits(32)) for i in range(4)] + [(0x0a, 1), (0x08, 1)]
    out = [{"reset_n": 0, "cs": 0, "we": 0, "address": 0, "write_data": 0}] * 2
    busy = 60
    while len(out) < cycles + 2:
        out += [{"reset_n": 1, "cs": 1, "we": 1, "address": a, "write_data": d} for a, d in write]
        out += [{"reset_n": 1, "cs": 0, "we": 0, "address": 0x09, "write_data": 0}] * busy
        write = [(0x20 + i, rnd.getrandbits(32)) for i in range(4)] + [(0x08, 2)]
    return out[:cycles + 2]


def design(name, work):
    """Return (files, random inputs, held inputs, outputs), as in compare.py."""
    def own(*names):
        return [os.path.join(ROOT, "designs", f"{n}.v") for n in names]
    dsp_in = {"write": 1, "din": 8, "gain0": 8, "gain1": 8, "op": 3}
    if name == "counter":
        return own(name), {}, {"rst": (1, 0), "en": (1, 1)}, {"count": 8}
    if name == "fifo":
        return own(name), {"write": 1, "read": 1, "din": 8}, {"rst": (1, 0)}, {"dout": 8}
    if name == "dsp":
        return own(*DSP), dsp_in, {"rst": (1, 0)}, {"result": 20}
    if name == "picorv32":
        return [os.path.join(fetch(name), "picorv32.v")], {}, {}, {}
    if name == "aes":
        rtl = os.path.join(fetch(name), "src", "rtl")
        return sorted(os.path.join(rtl, f) for f in os.listdir(rtl) if f.endswith(".v")), {}, {}, {}
    path = os.path.join(work, f"{name}.v")
    with open(path, "w") as f:
        f.write(dsp_chain(int(name[5:])))
    return [path, *own(*DSP)], dsp_in, {"rst": (1, 0)}, {"y": 20}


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


def cost(work, name, files):
    """Median time and peak memory of the estimate, the synthesis and OpenSTA."""
    d = os.path.join(work, f"time_{name}")
    os.makedirs(d, exist_ok=True)
    with open(f"{d}/synth.ys", "w") as f:
        f.write("".join(f'read_verilog -sv "{p}"\n' for p in files)
                + f"synth -flatten -top {name}\ndfflibmap -liberty ../synth.lib\nabc -liberty ../synth.lib\n"
                "opt_clean -purge\nwrite_verilog -noattr netlist.v\ntee -q -o cells.txt stat\n")
    with open(f"{d}/power.tcl", "w") as f:
        f.write(f"read_liberty {{{m.LIBERTY}}}\nread_verilog netlist.v\nlink_design {name}\n"
                f"create_clock -name c -period {m.PERIOD_NS} [get_ports clk]\n"
                "set_input_delay 0 -clock c [all_inputs]\n"
                "set_power_activity -input -activity 0.2\nreport_power\nexit\n")
    commands = {"estimate": [RTLPOWER, "--top", name, "--freq", "100", "--activity", "0.2", *files],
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
PICORV32_TB = """`timescale 1ns/1ps
module tb;
reg clk = 0, resetn = 0, mem_ready = 0; reg [31:0] mem_rdata = 0; wire [101:0] y;
reg [31:0] memory [0:255]; integer i;
always #5 clk = ~clk;
top u(.clk(clk), .resetn(resetn), .mem_ready(mem_ready), .mem_rdata(mem_rdata), .y(y));
initial begin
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
end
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
"""


def wrapper(name, files, inputs, outputs):
    if name == "picorv32":
        return PICORV32_TOP
    if name == "aes":
        return ("module top(input clk, reset_n, cs, we, input [7:0] address, input [31:0] write_data, "
                "output [31:0] y);\naes dut(clk, reset_n, cs, we, address, write_data, y);\nendmodule\n")
    (o, width), = outputs.items()
    return (f"module top(input clk, {', '.join(f'input [{w - 1}:0] {p}' for p, w in inputs.items())}, "
            f"output [{width - 1}:0] y);\n{name} dut(.clk(clk), "
            + ", ".join(f".{p}({p})" for p in inputs) + f", .{o}(y));\nendmodule\n")


def power(work, caps, name, files, random_in, held, outputs):
    """Return (average activity, OpenSTA uW, one-number uW, testbench uW) at 100 MHz."""
    cycles = {"dsp_x16": 500, "dsp_x64": 150}.get(name, 1000)
    inputs = {**random_in, **{h: 1 for h in held}}
    if name == "aes":
        inputs = {"reset_n": 1, "cs": 1, "we": 1, "address": 8, "write_data": 32}
    if name == "picorv32":
        inputs = {"resetn": 1, "mem_ready": 1, "mem_rdata": 32}
    top = wrapper(name, files, inputs, outputs)
    source = ""
    for path in files:
        with open(path) as f:
            source += f.read() + "\n"
    d = m.synthesise(work, f"power_{name}", source + top, caps)
    if name == "picorv32":
        with open(f"{d}/ref_tb.v", "w") as f:
            f.write(PICORV32_TB.replace("CYCLES", str(cycles)))
        m.run(["iverilog", "-g2012", "-DFUNCTIONAL", "-DUNIT_DELAY=", "-o", "ref.out",
               f"{m.CELL_MODELS}/primitives.v", f"{m.CELL_MODELS}/{m.LIBRARY}.v", "netlist.v", "ref_tb.v"], d)
        m.run(["vvp", "ref.out"], d)
    else:
        if name == "aes":
            vectors = aes_vectors(cycles)
        else:
            vectors = m.toggling(random_in, 0.5, cycles)
            # Unknown values must leave every pipeline stage before the reset ends.
            for i, v in enumerate(vectors):
                v.update({h: values[i >= 8] for h, values in held.items()})
        width = 32 if name == "aes" else sum(outputs.values())
        m.simulate(d, "ref", inputs, width, vectors, "clk")
    ref = m.energy(d, "ref", cycles, caps, "clk")
    os.remove(f"{d}/ref.vcd")
    bits = [n for p, t in ref["toggles"].items() if p in inputs for n in t]
    bits += [n for (_, pin), n in ref["pin_toggles"].items() if pin == "Q"]
    alpha = sum(bits) / len(bits) / cycles
    with open(f"{d}/ref_tb.v") as f:
        testbench = f.read() + "\n" + top
    with open(f"{d}/estimate_tb.v", "w") as f:
        f.write(testbench)
    results = []
    for how in (["--activity", f"{alpha:.4f}"], ["--testbench", f"{d}/estimate_tb.v"]):
        r = subprocess.run([RTLPOWER, "--top", name, "--freq", "100", *how, "--out", f"{d}/estimate", *files],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"rtlpower failed on {name}:\n{r.stdout[-1500:]}{r.stderr[-1500:]}")
        with open(f"{d}/estimate/report.json") as f:
            results.append(json.load(f)["dynamic_power_w"] * 1e6)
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
            files, *_ = design(name, work)
            cells, c = cost(work, name, files)
            reference = c["synthesis"][0] + c["opensta"][0]
            print(f"| {name} | {cells:,} | {c['estimate'][0]:.1f} s | {c['synthesis'][0]:.1f} + {c['opensta'][0]:.1f} s "
                  f"| {reference / c['estimate'][0]:.1f} | {c['estimate'][1]:.0f} MB "
                  f"| {max(c['synthesis'][1], c['opensta'][1]):.0f} MB |", flush=True)
        if powering:
            print("\n| Design | Average activity | OpenSTA (uW) | One number (uW) | Difference | Testbench (uW) "
                  "| Difference |\n| --- | --- | --- | --- | --- | --- | --- |", flush=True)
        for name in powering:
            alpha, ref, *estimates = power(work, caps, name, *design(name, work))
            print(f"| {name} | {alpha:.3f} | {ref:.0f} | "
                  + " | ".join(f"{e:.0f} | {100 * (e / ref - 1):+.0f}%" for e in estimates) + " |", flush=True)


if __name__ == "__main__":
    main()
