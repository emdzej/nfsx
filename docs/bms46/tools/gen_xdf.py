#!/usr/bin/env python3
"""
Generate TunerPro XDF definitions + a markdown map catalogue for the
BMS46 01119700F000 calibration family.

Usage:
    python3 -I gen_xdf.py <reference_full_dump.bin>

The reference must be an un-swapped (natural 68k byte order) 256 KB dump
of a 01119700F000* ECU. Map *structures* (pointers, dimensions) are
parsed out of that dump and cross-checked against data/maps.json; the
generator refuses to emit anything if a single map disagrees.

Outputs (relative to docs/bms46/):
    xdf/BMS46_01119700F000_full.xdf      addresses = ROM address (256 KB file)
    xdf/BMS46_01119700F000_partial.xdf   addresses = ROM - 0x8010 (32 KB file)
    maps.md                              catalogue of every map

See ../bin-layout.md for the struct formats this relies on.
"""
import json
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MAPS = json.loads((ROOT / "data" / "maps.json").read_text())
VARS = json.loads((ROOT / "data" / "variables.json").read_text())

FULL_SIZE = 0x40000
PARTIAL_BASE = 0x8010  # ROM address of byte 0 in a 32 KB "partial" dump
PARTIAL_SIZE = 0x8000
CAL_CRC_ADDR = 0xFFFA

PLACEHOLDER = re.compile(r"^[0-9a-f]{8}$")


def u16(d, o):
    return int.from_bytes(d[o:o + 2], "big")


def u32(d, o):
    return int.from_bytes(d[o:o + 4], "big")


def parse_struct(d, addr, entry):
    """Decode a Byte/Word Map2D or Byte Map3D struct at `addr`."""
    w = 2 if entry["datatype"] == "Word" else 1
    if entry["dim"] == "3D":
        in_x, in_z, out = u32(d, addr), u32(d, addr + 4), u32(d, addr + 8)
        nx, nz = d[addr + 12], d[addr + 13]
        ax = addr + 14
        az = ax + nx * w
        data = az + nz * w
        return dict(kind="3D", w=w, in_x=in_x, in_z=in_z, out=out, nx=nx, nz=nz,
                    ax=ax, az=az, data=data, end=data + nx * nz * w,
                    ptrs=(in_x, in_z, out))
    in_x, out = u32(d, addr), u32(d, addr + 4)
    n = u16(d, addr + 8)
    ax = addr + 10
    data = ax + n * w
    return dict(kind="2D", w=w, in_x=in_x, out=out, nx=n, nz=1,
                ax=ax, data=data, end=data + n * w, ptrs=(in_x, out))


def var(ptr):
    v = VARS.get("%06x" % (ptr & 0xFFFFFF))
    if v is None:
        raise SystemExit("unresolved RAM pointer 0x%06x" % ptr)
    return v


def var_is_placeholder(v):
    return bool(re.match(r"^(BYTE|WORD|DAT)_", v["name"]))


def fmt_num(x):
    s = ("%.6f" % x).rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def equation(v):
    f, o = float(v["factor"]), float(v["off"])
    if f == 1.0 and o == 0.0:
        return "X"
    eq = "X" if f == 1.0 else "X*%s" % fmt_num(f)
    if o > 0:
        eq += "+%s" % fmt_num(o)
    elif o < 0:
        eq += "-%s" % fmt_num(-o)
    return eq


def decimals(v):
    f, o = float(v["factor"]), float(v["off"])
    if f.is_integer() and float(o).is_integer():
        return 0
    return 3 if f < 0.01 else 2


def units(v):
    u = v.get("unit", "")
    return u[1:-1] if u.startswith("[") and u.endswith("]") else u


def scaled_range(v, w):
    raw_max = 0xFF if w == 1 else 0xFFFF
    a = 0 * v["factor"] + v["off"]
    b = raw_max * v["factor"] + v["off"]
    return min(a, b), max(a, b)


def title_of(addr, entry):
    n = entry["name"]
    return "Unknown_%05X" % addr if PLACEHOLDER.match(n) else n


CATEGORY_RULES = [
    ("Ignition", ("Ignition", "Dwell", "Knock")),
    ("Injection / Fuel", ("Injection", "Fallback_Injection", "Desired_Injection", "Fuel")),
    ("Air / Load (MAF, throttle)", ("MAF", "Throttle", "TPS", "Torque")),
    ("Idle (ICV)", ("ICV",)),
    ("Lambda", ("Lambda",)),
    ("DISA / intake", ("DISA",)),
    ("Cooling fan", ("EFAN",)),
    ("Emissions (SAI, EVAP)", ("SAI", "EVAP")),
    ("RPM / drivability", ("RPM",)),
    ("Sensor linearisation", ("Coolant_Temp", "Radiator_Temp", "Engine_IAT")),
]
OTHER = "Other (named)"
UNIDENTIFIED = "Unidentified (address only)"
CATEGORIES = [c for c, _ in CATEGORY_RULES] + [OTHER, UNIDENTIFIED, "Identification / checksum"]


def category_of(entry):
    n = entry["name"]
    if PLACEHOLDER.match(n):
        return UNIDENTIFIED
    for cat, prefixes in CATEGORY_RULES:
        if any(n == p or n.startswith(p + "_") or n.startswith(p) for p in prefixes):
            return cat
    return OTHER


def cat_index(name):
    # CATEGORYMEM is 1-based into the header CATEGORY list.
    return CATEGORIES.index(name) + 1


def embedded(addr, bits, rows=None, cols=None):
    a = ' mmedaddress="0x%X"' % addr if addr is not None else ""
    rc = ""
    if rows is not None:
        rc += ' mmedrowcount="%d"' % rows
    if cols is not None:
        rc += ' mmedcolcount="%d"' % cols
    # typeflags 0x00 = unsigned, big-endian (MC68336 is big-endian).
    return ('<EMBEDDEDDATA mmedtypeflags="0x00"%s mmedelementsizebits="%d"%s '
            'mmedmajorstridebits="0" mmedminorstridebits="0" />' % (a, bits, rc))


def axis_xml(axis_id, v, addr, count, bits):
    lo, hi = scaled_range(v, bits // 8)
    u = units(v)
    return "\n".join([
        '    <XDFAXIS id="%s" uniqueid="0x0">' % axis_id,
        "      " + embedded(addr, bits),
        "      <units>%s</units>" % escape(u) if u else "      <units />",
        "      <indexcount>%d</indexcount>" % count,
        "      <decimalpl>%d</decimalpl>" % decimals(v),
        "      <min>%s</min>" % fmt_num(lo),
        "      <max>%s</max>" % fmt_num(hi),
        "      <outputtype>1</outputtype>",
        "      <datatype>0</datatype>",
        "      <unittype>0</unittype>",
        '      <DALINK index="0" />',
        '      <MATH equation="%s"><VAR id="X" /></MATH>' % equation(v),
        "    </XDFAXIS>",
    ])


def label_axis_xml(axis_id, label):
    return "\n".join([
        '    <XDFAXIS id="%s" uniqueid="0x0">' % axis_id,
        '      <EMBEDDEDDATA mmedelementsizebits="8" mmedmajorstridebits="-32" mmedminorstridebits="0" />',
        "      <indexcount>1</indexcount>",
        "      <outputtype>4</outputtype>",
        "      <datatype>0</datatype>",
        "      <unittype>0</unittype>",
        '      <DALINK index="0" />',
        '      <LABEL index="0" value="%s" />' % escape(label, {'"': "&quot;"}),
        '      <MATH equation="X"><VAR id="X" /></MATH>',
        "    </XDFAXIS>",
    ])


def describe(addr, entry, m, base):
    vin = var(m["in_x"])
    parts = []
    if entry["summary"]:
        parts.append(entry["summary"])
    if m["kind"] == "3D":
        vz = var(m["in_z"])
        parts.append("%s = f(%s [rows], %s [cols])" % (var(m["out"])["name"], vin["name"], vz["name"]))
    else:
        parts.append("%s = f(%s)" % (var(m["out"])["name"], vin["name"]))
    parts.append("%s %s %dx%d, struct @0x%05X (ROM)" % (
        entry["datatype"], entry["dim"], m["nx"], m["nz"], addr))
    if PLACEHOLDER.match(entry["name"]):
        parts.append("Not yet identified - name is the struct address.")
    if any(var_is_placeholder(var(p)) for p in m["ptrs"]):
        parts.append("One or more variables are unidentified; their scaling is raw (X).")
    return "&#013;&#010;".join(escape(p) for p in parts)


def table_xml(uid, addr, entry, m, base):
    bits = 8 * m["w"]
    vout = var(m["out"])
    lo, hi = scaled_range(vout, m["w"])
    title = title_of(addr, entry)
    out = [
        '  <XDFTABLE uniqueid="0x%X" flags="0x0">' % uid,
        "    <title>%s</title>" % escape(title),
        "    <description>%s</description>" % describe(addr, entry, m, base),
        '    <CATEGORYMEM index="0" category="%d" />' % cat_index(category_of(entry)),
    ]
    if m["kind"] == "3D":
        # data[nx][nz] row-major: rows follow the first axis (in_x),
        # columns the second (in_z).
        out.append(axis_xml("x", var(m["in_z"]), m["az"] - base, m["nz"], bits))
        out.append(axis_xml("y", var(m["in_x"]), m["ax"] - base, m["nx"], bits))
        rows, cols = m["nx"], m["nz"]
    else:
        out.append(axis_xml("x", var(m["in_x"]), m["ax"] - base, m["nx"], bits))
        out.append(label_axis_xml("y", vout["name"]))
        rows, cols = 1, m["nx"]
    u = units(vout)
    out += [
        '    <XDFAXIS id="z">',
        "      " + embedded(m["data"] - base, bits, rows, cols),
        "      <units>%s</units>" % escape(u) if u else "      <units />",
        "      <decimalpl>%d</decimalpl>" % decimals(vout),
        "      <min>%s</min>" % fmt_num(lo),
        "      <max>%s</max>" % fmt_num(hi),
        "      <outputtype>1</outputtype>",
        '      <MATH equation="%s"><VAR id="X" /></MATH>' % equation(vout),
        "    </XDFAXIS>",
        "  </XDFTABLE>",
    ]
    return "\n".join(out)


def constant_xml(uid, title, desc, addr, bits, eq="X", outputtype=2):
    return "\n".join([
        '  <XDFCONSTANT uniqueid="0x%X" vislevel="1" flags="0x0">' % uid,
        "    <title>%s</title>" % escape(title),
        "    <description>%s</description>" % escape(desc),
        '    <CATEGORYMEM index="0" category="%d" />' % cat_index("Identification / checksum"),
        "    " + embedded(addr, bits),
        "    <decimalpl>0</decimalpl>",
        "    <outputtype>%d</outputtype>" % outputtype,
        "    <datatype>0</datatype>",
        "    <unittype>0</unittype>",
        '    <DALINK index="0" />',
        '    <MATH equation="%s"><VAR id="X" /></MATH>' % eq,
        "  </XDFCONSTANT>",
    ])


def ident_table_xml(uid, title, desc, addr, length):
    """ASCII string shown as a 1-row table of characters (outputtype 4)."""
    return "\n".join([
        '  <XDFTABLE uniqueid="0x%X" flags="0x0">' % uid,
        "    <title>%s</title>" % escape(title),
        "    <description>%s</description>" % escape(desc),
        '    <CATEGORYMEM index="0" category="%d" />' % cat_index("Identification / checksum"),
        '    <XDFAXIS id="x" uniqueid="0x0">',
        '      <EMBEDDEDDATA mmedelementsizebits="8" mmedmajorstridebits="-32" mmedminorstridebits="0" />',
        "      <indexcount>%d</indexcount>" % length,
        '      <MATH equation="X"><VAR id="X" /></MATH>',
        "    </XDFAXIS>",
        '    <XDFAXIS id="y" uniqueid="0x0">',
        '      <EMBEDDEDDATA mmedelementsizebits="8" mmedmajorstridebits="-32" mmedminorstridebits="0" />',
        "      <indexcount>1</indexcount>",
        '      <MATH equation="X"><VAR id="X" /></MATH>',
        "    </XDFAXIS>",
        '    <XDFAXIS id="z">',
        "      " + embedded(addr, 8, 1, length),
        "      <outputtype>4</outputtype>",
        '      <MATH equation="X"><VAR id="X" /></MATH>',
        "    </XDFAXIS>",
        "  </XDFTABLE>",
    ])


def header(title, size, desc):
    cats = "\n".join('    <CATEGORY index="0x%X" name="%s" />' % (i, escape(c))
                     for i, c in enumerate(CATEGORIES))
    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<XDFFORMAT version="1.70">',
        "  <XDFHEADER>",
        "    <flags>0x1</flags>",
        "    <fileversion>1.0</fileversion>",
        "    <deftitle>%s</deftitle>" % escape(title),
        "    <description>%s</description>" % desc,
        "    <author>nfsx (generated from BMS46-Wiki maps.json, see docs/bms46)</author>",
        '    <BASEOFFSET offset="0" subtract="0" />',
        '    <DEFAULTS datasizeinbits="8" sigdigits="2" outputtype="1" signed="0" lsbfirst="0" float="0" />',
        '    <REGION type="0xFFFFFFFF" startaddress="0x0" size="0x%X" regioncolor="0x0" regionflags="0x0" name="Binary File" desc="%s" />' % (size, escape(title)),
        cats,
        "  </XDFHEADER>",
    ])


def build(ref, partial):
    base = PARTIAL_BASE if partial else 0
    lo, hi = (PARTIAL_BASE, PARTIAL_BASE + PARTIAL_SIZE) if partial else (0, FULL_SIZE)
    kind = "32 KB partial (calibration) dump, file offset = ROM address - 0x8010" if partial \
        else "256 KB full dump, file offset = ROM address"
    desc = "&#013;&#010;".join(escape(s) for s in [
        "BMS46 (M43TU) calibration family 01119700F000*. %s." % kind,
        "Natural 68k (big-endian) byte order. A 16-bit byte-swapped file (ident reads '101179000F00...') must be un-swapped first.",
        "After editing, the calibration CRC-16/ARC at ROM 0xFFFA (over 0x8040-0xFFF9) MUST be recomputed: docs/bms46/tools/bms46_checksum.py --fix.",
        "Not valid for the 01119700EF00* family (different layout).",
    ])
    parts = [header("BMS46 01119700F000 (%s)" % ("partial 32 KB" if partial else "full 256 KB"),
                    PARTIAL_SIZE if partial else FULL_SIZE, desc)]
    uid = 0x100
    parts.append(ident_table_xml(uid, "Calibration ident (Datenstand)",
                                 "ASCII, 16 chars, stored 3x at ROM 0x8010/0x8020/0x8030. Must match the program ident prefix at 0x3FCB0.",
                                 0x8010 - base, 16)); uid += 1
    parts.append(ident_table_xml(uid, "Calibration Kennung",
                                 "ASCII Kennung at ROM 0x8040 (start of the CRC range). Compared against the program copy at 0x14040.",
                                 0x8040 - base, 0x35)); uid += 1
    parts.append(constant_xml(uid, "Calibration CRC-16 (stored)",
                              "CRC-16/ARC (poly 0xA001 reflected, init 0) over ROM 0x8040-0xFFF9, stored big-endian. Informational: TunerPro will not recompute it.",
                              CAL_CRC_ADDR - base, 16)); uid += 1
    if not partial:
        parts.append(constant_xml(uid, "Program CRC-16 (stored)",
                                  "CRC-16/ARC over ROM 0x10000-0x14453 + 0x144D0-0x3755F, stored at 0x37560 (location from the end pointer at 0x3755C).",
                                  0x37560, 16)); uid += 1
    count = 0
    for a, e in sorted(MAPS.items(), key=lambda kv: int(kv[0], 16)):
        addr = int(a, 16)
        m = parse_struct(ref, addr, e)
        if not (lo <= addr and m["end"] <= hi):
            continue
        parts.append(table_xml(0x1000 + count, addr, e, m, base))
        count += 1
    parts.append("</XDFFORMAT>\n")
    return "\n".join(parts), count


def catalogue(ref):
    rows = ["# BMS46 map catalogue (01119700F000 family)", "",
            "Generated by `tools/gen_xdf.py` from `data/maps.json` + `data/variables.json`,",
            "with struct layout parsed from a reference dump. ROM = address in a full",
            "256 KB dump; Partial = offset in a 32 KB calibration dump (ROM - 0x8010).",
            "Axis/data addresses point at the first element. Scaling is `raw * factor + offset`",
            "from the input/output RAM variable; *(raw)* means the variable is not identified.", "",
            "| ROM struct | Partial | Name | Type | Size | X axis (rows for 3D) | Z axis (cols) | Output | Axis @ | Data @ | Summary |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]

    def vdesc(p):
        v = var(p)
        if var_is_placeholder(v):
            return "`%s` *(raw)*" % v["name"]
        u = units(v)
        return "%s%s (%s)" % (v["name"], " [%s]" % u if u else "", equation(v))

    for a, e in sorted(MAPS.items(), key=lambda kv: int(kv[0], 16)):
        addr = int(a, 16)
        m = parse_struct(ref, addr, e)
        partial = "0x%04X" % (addr - PARTIAL_BASE) if addr < PARTIAL_BASE + PARTIAL_SIZE else "-"
        zax = vdesc(m["in_z"]) if m["kind"] == "3D" else ""
        axis_at = "0x%05X" % m["ax"] + (" / 0x%05X" % m["az"] if m["kind"] == "3D" else "")
        rows.append("| 0x%05X | %s | %s | %s %s | %dx%d | %s | %s | %s | %s | 0x%05X | %s |" % (
            addr, partial, title_of(addr, e), e["datatype"], e["dim"], m["nx"], m["nz"],
            vdesc(m["in_x"]), zax, vdesc(m["out"]), axis_at, m["data"],
            e["summary"].replace("|", "/")))
    return "\n".join(rows) + "\n"


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    ref = Path(sys.argv[1]).read_bytes()
    if len(ref) != FULL_SIZE:
        raise SystemExit("reference must be a 256 KB full dump")
    if not ref[0x8010:0x801C] == b"01119700F000":
        raise SystemExit("reference is not a 01119700F000 calibration (or is byte-swapped): %r"
                         % ref[0x8010:0x8020])
    # Cross-check every map struct against maps.json before emitting.
    for a, e in MAPS.items():
        addr = int(a, 16)
        m = parse_struct(ref, addr, e)
        if any((p >> 16) != 0xFF for p in m["ptrs"]):
            raise SystemExit("map %s @%s: struct pointers are not RAM (0x00FFxxxx)" % (e["name"], a))
        if (m["nx"], m["nz"]) != (e["size_x"], e["size_z"]):
            raise SystemExit("map %s @%s: size %dx%d != maps.json %dx%d"
                             % (e["name"], a, m["nx"], m["nz"], e["size_x"], e["size_z"]))
        for p in m["ptrs"]:
            var(p)
    full, n_full = build(ref, partial=False)
    part, n_part = build(ref, partial=True)
    (ROOT / "xdf" / "BMS46_01119700F000_full.xdf").write_text(full)
    (ROOT / "xdf" / "BMS46_01119700F000_partial.xdf").write_text(part)
    (ROOT / "maps.md").write_text(catalogue(ref))
    print("full.xdf: %d tables, partial.xdf: %d tables, maps.md: %d rows" % (n_full, n_part, len(MAPS)))


if __name__ == "__main__":
    main()
