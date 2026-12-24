"""Estimate power from a Yosys JSON netlist. The rtlpower command runs this."""
import argparse
import json
import os
import sys

from . import activity, model, netlist, report

INCOMPLETE = 3      # exit status when some cells could not be priced


def main():
    p = argparse.ArgumentParser(prog="engine")
    p.add_argument("netlist")
    p.add_argument("--top", required=True)
    p.add_argument("--freq", type=float, required=True, help="clock frequency in MHz")
    how = p.add_mutually_exclusive_group(required=True)
    how.add_argument("--activity", type=float, help="one value for the whole design")
    how.add_argument("--vcd", help="waveform from simulating this netlist")
    p.add_argument("--cycle", type=float, help="ns per operation, for a design with no clock")
    p.add_argument("--vdd", type=float, required=True)
    p.add_argument("--out", help="folder for report.txt and report.json")
    p.add_argument("--source", action="append", default=[], help="Verilog file name to show")
    p.add_argument("--note", action="append", default=[], help="extra warning for the report")
    a = p.parse_args()
    try:
        cells = netlist.load(a.netlist, a.top)
        measured = activity.Activity(a.netlist, a.vcd, a.top, cells, a.cycle) if a.vcd else None
        e = model.estimate(cells, a.vdd, a.freq * 1e6, a.activity, activity=measured)
        e.warnings.extend((measured.warnings if measured else []) + a.note)
        out = report.text(e, a.top, a.source)
        if a.out:
            with open(os.path.join(a.out, "report.txt"), "w") as f:
                f.write(out)
            with open(os.path.join(a.out, "report.json"), "w") as f:
                json.dump(report.as_dict(e, a.top, a.source), f, indent=2)
    except (netlist.NetlistError, model.ModelError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(out)
    return INCOMPLETE if e.unsupported else 0


if __name__ == "__main__":
    sys.exit(main())
