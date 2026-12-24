"""Put the reports of several separate designs together. rtlpower runs this when
the Verilog files hold more than one design. The powers are never added up."""
import json
import os
import sys

from .report import watts


def text(designs, failed):
    width = max(len(n) for n in ["Design", *(d["top"] for d in designs), *failed]) + 2
    lines = [f"{len(designs) + len(failed)} separate designs, each estimated by itself", "",
             f"{'Design':<{width}}{'Dynamic':>10}{'Leakage, 25 C':>16}"]
    for d in designs:
        lines.append(f"{d['top']:<{width}}{watts(d['dynamic_power_w']):>10}"
                     f"{watts(d['leakage']['at_temperature_c']['25']['total_w']):>16}"
                     + ("" if d["complete"] else "  INCOMPLETE"))
    lines += [f"{name:<{width}}no result: {why}" for name, why in failed.items()]
    return "\n".join(lines + ["", ""])


def main(folder, names):
    designs, failed, reports = [], {}, []
    for name in names:
        part = os.path.join(folder, name)
        try:
            with open(os.path.join(part, "report.json")) as f:
                designs.append(json.load(f))
            with open(os.path.join(part, "report.txt")) as f:
                reports.append(f.read())
        except OSError:
            with open(os.path.join(part, "errors.txt")) as f:
                errors = [line.strip() for line in f if "error" in line.lower()]
            failed[name] = errors[0] if errors else "unknown error"
    out = "\n".join([text(designs, failed), *reports])
    with open(os.path.join(folder, "report.txt"), "w") as f:
        f.write(out)
    with open(os.path.join(folder, "report.json"), "w") as f:
        json.dump({"designs": designs, "failed": failed}, f, indent=2)
    print(out)
    if not designs:
        return 1
    return 3 if failed or not all(d["complete"] for d in designs) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
