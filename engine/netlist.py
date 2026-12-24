"""Read the generic netlist that Yosys writes with `write_json`."""
import json
from dataclasses import dataclass, field


class NetlistError(Exception):
    """The netlist file is missing, malformed, or does not contain the top module."""


@dataclass
class Cell:
    name: str
    type: str
    params: dict = field(default_factory=dict)
    pins: dict = field(default_factory=dict)   # port -> list of bits, lowest first
    source: str = ""


def _number(value):
    """Yosys writes parameters as binary strings; return an int where that is possible."""
    if isinstance(value, str) and value and set(value) <= {"0", "1"}:
        return int(value, 2)
    return value


def load(path, top):
    """Return the list of cells in module `top`."""
    try:
        with open(path) as f:
            modules = json.load(f)["modules"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise NetlistError(f"cannot read netlist {path}: {e}") from e
    if top not in modules:
        raise NetlistError(f"module '{top}' is not in the netlist (found: {', '.join(modules) or 'none'})")
    try:
        return [Cell(name=name, type=c["type"],
                     params={k: _number(v) for k, v in c.get("parameters", {}).items()},
                     pins=c["connections"],
                     source=c.get("attributes", {}).get("src", ""))
                for name, c in modules[top].get("cells", {}).items()]
    except (KeyError, TypeError, AttributeError) as e:
        raise NetlistError(f"netlist {path} has a malformed cell: {e!r}") from e


def is_constant(bit):
    """Net bits are integers in the JSON; constants are the strings 0, 1, x and z."""
    return isinstance(bit, str)
