"""Small circuits for the tests, without a sheet and without KiCad."""

from kicad_terrarium.core.connections import check_connections
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin


def a_part(
    reference, *pins, value="", symbol="Lib:Part", footprint="", fitted=True, description=""
):
    """A part with its pins, each written as "number name net" or "number name net type"."""
    read = []
    for pin in pins:
        number, name, net, *kind = pin.split(" ")
        read.append(Pin(number, name, *(kind or ["passive"]), net.replace("-", "", net == "-")))
    known = "/", fitted, True, tuple(read), description
    return NetPart(reference, value, footprint, symbol, *known)


def a_resistor(reference, one, other, value="10k"):
    return a_part(reference, f"1 ~ {one}", f"2 ~ {other}", value=value, symbol="Device:R")


def problems(*parts, lost=(), cathodes=None, **known):
    nets: dict[str, list] = {}
    for part in parts:
        for pin in part.pins:
            if pin.net:
                nets.setdefault(pin.net, []).append((part.reference, pin))
    circuit = Netlist({part.reference: part for part in parts}, nets, {}, None, {}, tuple(lost))
    return [*check_connections(circuit, cathodes or {}, **known)]


def codes(*parts, **known):
    return [code for _level, code, _message in problems(*parts, **known)]
