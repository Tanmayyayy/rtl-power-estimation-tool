#!/usr/bin/env python3
"""Draw the README chart from the benchmark tables in docs/power-model.md."""
import os

DOCS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs")
NAMES = {"counter": "Counter", "fifo": "FIFO", "dsp": "DSP block", "picorv32": "PicoRV32 processor",
         "chacha": "ChaCha cipher", "aes": "AES", "sha512": "SHA-512", "fft128": "128-point FFT",
         "biriscv": "biRISC-V processor", "aes_pipelined": "Pipelined AES", "dsp_x4": "4 linked DSP blocks",
         "dsp_x16": "16 linked DSP blocks", "dsp_x64": "64 linked DSP blocks"}
THEMES = {"light": ("#ffffff", "#191919", "#666666", "#dddddd", "#257de0", "#f47230"),
          "dark": ("#191919", "#efefef", "#9c9c9c", "#3a3a3a", "#338ced", "#e76624")}
WIDTH, TOP, ROW = 880, 92, 28
BARS = (250, 480)       # left and right edge of each panel
DOTS = (560, 850)
LOW, HIGH = -40, 60     # range of the power axis, in percent


def table(text, heading):
    """{design: [other columns]} of the table whose header line contains `heading`."""
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith("| Design") and heading in line)
    rows = {}
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            return rows
        name, *rest = [c.strip() for c in line.strip("|").split("|")]
        rows[name] = rest


def draw(cost, power, theme):
    paper, ink, muted, line, blue, orange = THEMES[theme]
    names = sorted(cost, key=lambda n: int(cost[n][0].replace(",", "")))
    bottom = TOP + ROW * len(names)
    out = []

    def text(x, y, s, color=ink, size=13, anchor="start", weight="normal"):
        out.append(f'<text x="{x:.1f}" y="{y:.1f}" fill="{color}" font-size="{size}" text-anchor="{anchor}" '
                   f'font-weight="{weight}">{s}</text>')

    def at(percent):
        return DOTS[0] + (percent - LOW) / (HIGH - LOW) * (DOTS[1] - DOTS[0])

    text(16, 28, "Design", weight="bold")
    text(16, 46, "SKY130 cells after synthesis", muted, 12)
    text(BARS[0], 28, "Times faster", weight="bold")
    text(BARS[0], 46, "than synthesis + OpenSTA", muted, 12)
    text(DOTS[0], 28, "Power, compared with OpenSTA", weight="bold")
    for x, color, label in ((DOTS[0] + 5, blue, "one number"), (DOTS[0] + 110, orange, "testbench")):
        out.append(f'<circle cx="{x}" cy="42" r="5" fill="{color}"/>')
        text(x + 10, 46, label, muted, 12)
    for p in range(LOW, HIGH + 1, 20):
        out.append(f'<line x1="{at(p):.1f}" x2="{at(p):.1f}" y1="{TOP - 8}" y2="{bottom}" '
                   f'stroke="{muted if p == 0 else line}" stroke-width="1"/>')
        text(at(p), TOP - 14, f"{p:+d}%" if p else "0", muted, 11, "middle")
    fastest = max(float(c[3]) for c in cost.values())
    for i, name in enumerate(names):
        y = TOP + ROW * i + ROW / 2
        cells, times = cost[name][0], float(cost[name][3])
        text(16, y + 4, NAMES.get(name, name))
        text(BARS[0] - 14, y + 4, cells, muted, 12, "end")
        end = BARS[0] + times / fastest * (BARS[1] - BARS[0])
        out.append(f'<path d="M{BARS[0]} {y - 7}H{end - 3:.1f}q3 0 3 3v8q0 3 -3 3H{BARS[0]}z" fill="{blue}"/>')
        text(end + 7, y + 4, f"{times:.0f}x", size=12)
        one, bench = (at(float(power[name][k].rstrip("%"))) for k in (3, 5))
        out.append(f'<line x1="{one:.1f}" x2="{bench:.1f}" y1="{y}" y2="{y}" stroke="{muted}" stroke-width="2"/>')
        for x, color in ((one, blue), (bench, orange)):
            out.append(f'<circle cx="{x:.1f}" cy="{y}" r="5" fill="{color}" stroke="{paper}" stroke-width="2"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {bottom + 14}" '
            f'font-family="-apple-system, Segoe UI, Helvetica, Arial, sans-serif">\n'
            f'<title>Speed and accuracy for each design</title>\n'
            f'<rect width="{WIDTH}" height="{bottom + 14}" rx="8" fill="{paper}"/>\n' + "\n".join(out) + "\n</svg>\n")


if __name__ == "__main__":
    with open(os.path.join(DOCS, "power-model.md")) as f:
        document = f.read()
    cost = table(document, "SKY130 cells")
    power = table(document[document.index("SKY130 cells"):], "Average activity")
    for theme in THEMES:
        with open(os.path.join(DOCS, "images", f"results-{theme}.svg"), "w", newline="\n") as f:
            f.write(draw(cost, power, theme))
