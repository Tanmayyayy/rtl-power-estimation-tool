"""Measured switching activity, read from a simulation of the generic netlist.

The rtlpower command simulates the netlist itself, not the original RTL, so every
net between two generic cells has a measured value.
"""
import json
import re
from collections import Counter

from .netlist import NetlistError, is_constant


def _plain(name):
    """Undo the escaping that Icarus applies to names made by Yosys."""
    return name[1:].replace("\\\\", "\\") if name.startswith("\\") else name


def read_vcd(path):
    """Return ({signal: (toggles, rising edges, last value) per bit}, duration in ns)."""
    names, width, value, toggles, rises = {}, {}, {}, {}, {}
    depth, scale, first, now, header = 0, None, None, 0, ""
    with open(path) as f:
        for line in f:
            if scale is None:
                header += line
                m = re.search(r"\$timescale\s+(\d+)\s*([munpf]?s)\s+\$end", header)
                if m:
                    scale = int(m[1]) * {"s": 1e9, "ms": 1e6, "us": 1e3, "ns": 1, "ps": 1e-3, "fs": 1e-6}[m[2]]
                continue
            t = line.split()
            if not t:
                continue
            if t[0] == "$scope":
                depth += 1
            elif t[0] == "$var":
                key = t[3]
                names.setdefault(key, []).append(_plain(t[4]))
                width[key] = int(t[2])
                toggles[key], rises[key] = [0] * width[key], [0] * width[key]
            elif t[0][0] == "#":
                now = int(t[0][1:])
                first = now if first is None else first
            elif t[0][0] == "b" or (t[0][0] in "01xzXZ" and len(t) == 1):
                bits, key = (t[0][1:], t[1]) if t[0][0] == "b" else (t[0][0], t[0][1:])
                if key not in width:
                    continue
                bits = bits.rjust(width[key], "0" if bits[0] in "01" else bits[0])[::-1]
                old = value.get(key)
                if old:
                    up, change = rises[key], toggles[key]
                    for i, (a, b) in enumerate(zip(old, bits)):
                        if a != b and a in "01" and b in "01":
                            change[i] += 1
                            up[i] += b == "1"
                value[key] = bits
    if not depth or scale is None:
        raise NetlistError("the testbench never simulated the top module")
    signals = {n: (toggles[k], rises[k], value.get(k, "x" * width[k])) for k, refs in names.items() for n in refs}
    return signals, (now - (first or 0)) * scale


class Activity:
    """How often each net bit changes per clock cycle."""

    def __init__(self, netlist_path, vcd_path, top, cells, cycle_ns=None):
        signals, duration = read_vcd(vcd_path)
        with open(netlist_path) as f:
            nets = json.load(f)["modules"][top]["netnames"]
        self.toggles, self.rises, unknown = {}, {}, set()
        for name, net in nets.items():
            if name in signals:
                for bit, t, r, last in zip(net["bits"], *signals[name]):
                    self.toggles[bit], self.rises[bit] = t, r
                    if last not in "01":
                        unknown.add(bit)

        # A net without data must not be mistaken for a net that never changes.
        used = {b for c in cells for bits in c.pins.values() for b in bits if not is_constant(b)}
        missing = used - self.toggles.keys()
        if missing:
            raise NetlistError(f"{len(missing)} nets are missing from the simulation waveform")

        # Only registers are checked: Yosys gives logic an unknown output on purpose
        # when nothing uses it.
        self.warnings = []
        registers = {b for c in cells for b in c.pins.get("Q", [])}
        share = len(unknown & registers) / max(len(registers), 1)
        if share > 0.05:
            self.warnings.append(f"{100 * share:.0f}% of the register bits were still unknown (x) when the simulation "
                                 "ended. They count as idle, so the estimate may be too low. If they should have a "
                                 "value, reset the design for longer.")

        clocks = Counter()
        for c in cells:
            if "CLK" in c.pins:
                clocks[c.pins["CLK"][0]] += len(c.pins["Q"])
        if clocks:
            self.cycles = self.rises[clocks.most_common(1)[0][0]]
        elif cycle_ns:
            self.cycles = duration / cycle_ns
        else:
            raise NetlistError("the design has no clock, so give the length of one operation "
                               "in the testbench with --cycle NS")
        if self.cycles < 1:
            raise NetlistError("the testbench finished without a complete clock cycle")

    def of(self, bits):
        """Average activity of the bits in `bits` that are not constants."""
        counts = [self.toggles[b] for b in bits if not is_constant(b)]
        return sum(counts) / len(counts) / self.cycles if counts else 0.0

    def clock_rate(self, bit):
        """Edges of this clock compared with the main clock, for divided or gated clocks."""
        return self.rises[bit] / self.cycles
