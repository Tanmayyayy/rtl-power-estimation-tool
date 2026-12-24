"""Measure the energy per clock cycle of a small Verilog block built from SKY130.

Steps: Yosys maps the block to sky130_fd_sc_hd cells, Icarus simulates it with
random inputs, and OpenSTA turns the switching into power.

The result counts the block's internal energy, the nets inside it, and the
charge drawn by its own input pins. Its outputs are unloaded, because the block
they drive pays for that charge.
"""
import json
import os
import random
import re
import subprocess

PDK = os.path.realpath(os.environ.get("SKY130_PDK", os.path.expanduser("~/.ciel/sky130A")))
LIBRARY = "sky130_fd_sc_hd"
CORNER = "tt_025C_1v80"
VDD = 1.8
PERIOD_NS = 10
# Leakage depends strongly on temperature, so it is read at both typical corners.
LEAKAGE_CORNERS = {"25": "tt_025C_1v80", "100": "tt_100C_1v80"}


def liberty_path(corner):
    return f"{PDK}/libs.ref/{LIBRARY}/lib/{LIBRARY}__{corner}.lib"


LIBERTY = liberty_path(CORNER)
CELL_MODELS = f"{PDK}/libs.ref/{LIBRARY}/verilog"
# Cells OpenLane does not use for synthesis (tiny drives, clock and power cells).
EXCLUDE_LISTS = [f"{PDK}/libs.tech/openlane/{LIBRARY}/{n}"
                 for n in ("no_synth.cells", "drc_exclude.cells")]


def run(command, cwd):
    """Run a tool and return its output, raising with that output on failure."""
    r = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{command[0]} failed in {cwd}:\n{r.stdout[-2000:]}{r.stderr[-2000:]}")
    return r.stdout


def liberty_cells(text):
    """Yield (name, start, end) for every cell group in a Liberty file."""
    for m in re.finditer(r'^\s*cell\s*\(\s*"?([\w]+)"?\s*\)\s*\{', text, re.M):
        depth, i = 1, m.end()
        while depth:
            c = text[i]
            depth += (c == "{") - (c == "}")
            i += 1
        yield m[1], m.start(), i


def prepare(work):
    """Write the Liberty file used for mapping and return input pin capacitances in fF."""
    os.makedirs(work, exist_ok=True)
    excluded = set()
    for path in EXCLUDE_LISTS:
        with open(path) as f:
            excluded |= {line.strip() for line in f if line.strip() and not line.startswith("#")}
    with open(LIBERTY) as f:
        text = f.read()
    out, last, caps = [], 0, {}
    for name, start, end in liberty_cells(text):
        body = text[start:end]
        pins = {}
        for m in re.finditer(r'^        pin\s*\(\s*"?(\w+)"?\s*\)\s*\{(.*?)^        \}', body, re.M | re.S):
            cap = re.search(r"^\s*capacitance\s*:\s*([\d.eE+-]+)", m[2], re.M)
            if cap and re.search(r'direction\s*:\s*"input"', m[2]):
                pins[m[1]] = float(cap[1]) * 1000
        caps[name] = pins
        if name in excluded:
            out.append(text[last:start])
            last = end
    out.append(text[last:])
    with open(f"{work}/synth.lib", "w") as f:
        f.write("".join(out))
    return caps


def cell_leakage(corner):
    """{cell: leakage in nW}, averaged over the cell's input states by the library."""
    with open(liberty_path(corner)) as f:
        text = f.read()
    if not re.search(r'leakage_power_unit\s*:\s*"1nW"', text):
        raise RuntimeError(f"{corner}: leakage is not in nW")
    out = {}
    for name, start, end in liberty_cells(text):
        value = re.search(r"cell_leakage_power\s*:\s*([\d.eE+-]+)", text[start:end])
        if value:
            out[name] = float(value[1])
    return out


def mapped_cells(d):
    """The SKY130 cell types in a mapped netlist, one entry per instance."""
    with open(f"{d}/netlist.json") as f:
        return [c["type"] for c in json.load(f)["modules"]["top"]["cells"].values()]


def reference_leakage(d, corner):
    """Leakage of a mapped netlist according to OpenSTA, in nW."""
    with open(f"{d}/leakage.tcl", "w") as f:
        f.write(f"read_liberty {{{liberty_path(corner)}}}\nread_verilog netlist.v\nlink_design top\n"
                "create_clock -name c -period 10\nreport_power -digits 6\nexit\n")
    row = re.search(r"^Total\s+\S+\s+\S+\s+(\S+)", run(["sta", "-exit", "leakage.tcl"], d), re.M)
    return float(row[1]) * 1e9


def synthesise(work, name, verilog, caps):
    """Map `verilog` (top module `top`) to SKY130 cells; return the working directory."""
    d = f"{work}/{name}"
    os.makedirs(d, exist_ok=True)
    with open(f"{d}/design.v", "w") as f:
        f.write(verilog)
    run(["yosys", "-q", "-p",
         "read_verilog design.v; synth -flatten -top top; dfflibmap -liberty ../synth.lib; "
         "abc -liberty ../synth.lib; opt_clean -purge; "
         "write_verilog -noattr netlist.v; write_json netlist.json"], d)
    return d


def read_vcd(path):
    """Return ({top-level signal: [toggles per bit]}, {(instance, pin): toggles})."""
    scope, names, value, toggles, width = [], {}, {}, {}, {}
    with open(path) as f:
        for line in f:
            t = line.split()
            if not t:
                continue
            if t[0] == "$scope":
                scope.append(t[2])
            elif t[0] == "$upscope":
                scope.pop()
            elif t[0] == "$var":
                names.setdefault(t[3], []).append((len(scope), scope[-1], t[4]))
                width[t[3]] = int(t[2])
            elif line[0] == "b" or (line[0] in "01xz" and len(t) == 1):
                bits, key = (t[0][1:], t[1]) if line[0] == "b" else (line[0], t[0][1:])
                bits = bits.rjust(width[key], "0" if bits[0] in "01" else bits[0])[::-1]
                old, count = value.get(key), toggles.setdefault(key, [0] * width[key])
                if old:
                    for i, (a, b) in enumerate(zip(old, bits)):
                        if a != b and a in "01" and b in "01":
                            count[i] += 1
                value[key] = bits
    ports, pins = {}, {}
    for key, refs in names.items():
        for depth, inst, signal in refs:
            count = toggles.get(key, [0] * width[key])
            if depth == 2:
                ports[signal] = count
            elif depth == 3:
                pins[inst, signal] = sum(count)
    return ports, pins


def simulate(d, tag, inputs, output_width, vectors, clock=None, settle=2):
    """Drive the mapped netlist. `vectors` is a list of {port: value}, one per cycle.

    The first `settle` entries bring the design to a known state and are not measured.
    """
    lines = ["`timescale 1ns/1ps", "module tb;"]
    lines += [f"reg [{w - 1}:0] {p} = 0;" for p, w in inputs.items()]
    if clock:
        lines.append(f"reg {clock} = 0; always #{PERIOD_NS / 2} {clock} = ~{clock};")
    lines.append(f"wire [{output_width - 1}:0] y;")
    ports = [f".{p}({p})" for p in inputs] + ([f".{clock}({clock})"] if clock else []) + [".y(y)"]
    lines.append(f"top u({', '.join(ports)});")
    lines.append("initial begin #1;")
    last = {}
    for i, v in enumerate(vectors):
        if i == settle:
            lines.append(f'$dumpfile("{tag}.vcd"); $dumpvars(0, u);')
        lines += [f"{p} = {inputs[p]}'h{x:x};" for p, x in v.items() if last.get(p) != x]
        last.update(v)
        lines.append(f"#{PERIOD_NS};")
    lines.append('if (^y === 1\'bx) $fatal(1, "the outputs are still unknown: reset is too short");')
    lines.append("$finish; end endmodule")
    with open(f"{d}/{tag}_tb.v", "w") as f:
        f.write("\n".join(lines))
    run(["iverilog", "-g2012", "-DFUNCTIONAL", "-DUNIT_DELAY=", "-o", f"{tag}.out",
         f"{CELL_MODELS}/primitives.v", f"{CELL_MODELS}/{LIBRARY}.v", "netlist.v", f"{tag}_tb.v"], d)
    run(["vvp", f"{tag}.out"], d)


def energy(d, tag, cycles, caps, clock=None):
    """Return the measured energies of a simulated block, in fJ per clock cycle."""
    ports, pins = read_vcd(f"{d}/{tag}.vcd")
    with open(f"{d}/netlist.json") as f:
        module = json.load(f)["modules"]["top"]

    # OpenSTA gives pins that never toggle a default activity, so state zero.
    # The netlist is checked because the simulation models also have internal signals.
    real = {(i.replace("\\", ""), p) for i, c in module["cells"].items() for p in c["connections"]}
    idle = [f"{i}/{p}" for (i, p), n in pins.items() if n == 0 and (i, p) in real]
    still = [f"set_power_activity -pins [get_pins {{{p}}}] -activity 0 -duty 0" for p in idle]
    clock_port = f"[get_ports {clock}]" if clock else ""
    script = [f"read_liberty {{{LIBERTY}}}", "read_verilog netlist.v", "link_design top",
              f"create_clock -name c -period {PERIOD_NS} {clock_port}",
              "set_input_delay 0 -clock c [all_inputs]",
              "set_input_transition 0.1 [all_inputs]", "set_load 0 [all_outputs]",
              "set_power_activity -input -activity 0 -duty 0",
              f"read_power_activities -scope tb/u -vcd {tag}.vcd", *still,
              "report_power -digits 6", "exit"]
    if clock:
        script.insert(4, "set_clock_transition 0.1 c")
    with open(f"{d}/{tag}.tcl", "w") as f:
        f.write("\n".join(script))
    text = run(["sta", "-exit", f"{tag}.tcl"], d)
    row = re.search(r"^Total\s+(\S+)\s+(\S+)", text, re.M)
    if not row or "Error" in text:
        raise RuntimeError(f"OpenSTA gave no usable result for {d}/{tag}:\n{text[-1500:]}")
    to_fj = PERIOD_NS * 1e6  # W during one cycle -> fJ

    load = {}
    for cell in module["cells"].values():
        for pin, bits in cell["connections"].items():
            load[bits[0]] = load.get(bits[0], 0) + caps[cell["type"]].get(pin, 0)
    pin_charge = {True: 0.0, False: 0.0}
    for port, info in module["ports"].items():
        if info["direction"] == "input":
            for bit, n in zip(info["bits"], ports[port]):
                pin_charge[port == clock] += load.get(bit, 0) * VDD ** 2 * n / 2 / cycles
    return {"internal": float(row[1]) * to_fj, "nets": float(row[2]) * to_fj,
            "input_pins": pin_charge[False], "clock_pins": pin_charge[True],
            "total": (float(row[1]) + float(row[2])) * to_fj + sum(pin_charge.values()),
            "cells": len(module["cells"]), "toggles": ports, "pin_toggles": pins}


def toggling(widths, alpha, cycles, seed=1):
    """Random vectors in which every input bit changes with probability `alpha`."""
    rnd, state, out = random.Random(seed), {p: 0 for p in widths}, []
    for p, w in widths.items():
        state[p] = rnd.getrandbits(w)
    for _ in range(cycles + 2):
        for p, w in widths.items():
            for b in range(w):
                if rnd.random() < alpha:
                    state[p] ^= 1 << b
        out.append(dict(state))
    return out
