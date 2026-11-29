# BMS46 (M43TU DME)

> **The canonical, maintained version of this research is the BMS46 wiki:
> <https://bms46-wiki.emdzej.pl>** ([repo](https://github.com/emdzej/bms46-wiki)).
> It adds the pinout, DS2/fault-code pages and ongoing map identification.
> This folder is a snapshot kept next to the nfsx read support.

Research and tuning definitions for the BMS46 engine ECU (M43TU, e.g.
E46 316i/318i), program family `01119700F000*`. Built on
[Bartek0x00/BMS46-Wiki](https://github.com/Bartek0x00/BMS46-Wiki) and
[XeTK/BMW-BMS46-Flasher](https://github.com/XeTK/BMW-BMS46-Flasher).

| File | What |
|---|---|
| [bin-layout.md](bin-layout.md) | **Binary layout**: memory map, every structural field, map struct formats, scaling, checksums, variant compatibility |
| [maps.md](maps.md) | Catalogue of all 239 maps: ROM/partial addresses, dimensions, axis/output variables and scaling |
| [research-notes.md](research-notes.md) | Sources, method (Ghidra, dump comparison), open questions |
| [xdf/BMS46_01119700F000_full.xdf](xdf/BMS46_01119700F000_full.xdf) | TunerPro XDF for **256 KB full** dumps (241 tables, 2 constants) |
| [xdf/BMS46_01119700F000_partial.xdf](xdf/BMS46_01119700F000_partial.xdf) | TunerPro XDF for **32 KB partial** dumps (file offset 0 = ROM `0x8010`; 238 tables, 1 constant) |
| [tools/bms46_checksum.py](tools/bms46_checksum.py) | Verify / fix boot, program and calibration CRC-16s; un-swap byte-swapped dumps |
| [tools/gen_xdf.py](tools/gen_xdf.py) | Regenerates the XDFs + `maps.md` from `data/` and a reference dump |
| [data/](data) | `maps.json` / `variables.json` from BMS46-Wiki (MIT, see licence file) |

## Quick facts

- MC68336 (CPU32, big-endian). 256 KB flash: boot `0x0000`, NV
  `0x4000–0x7FFF`, **calibration `0x8000–0xFFFF`**, program
  `0x10000–0x3FFFF`.
- Calibration CRC: CRC-16/ARC over `0x8040–0xFFF9`, stored big-endian at
  `0xFFFA`. **Recompute it after every edit.**
- "Partial" 32 KB files start at ROM `0x8010`.
- Byte-swapped dumps exist: ident `101179000F00…` means swapped.

## Workflow

```bash
nfsx directmode read --variant BMS46 -m full -o dump.bin   # read (read-only support)
# edit in TunerPro with xdf/BMS46_01119700F000_full.xdf
python3 -I docs/bms46/tools/bms46_checksum.py dump.bin --fix
```

Writing BMS46 is **not** supported by nfsx yet (see research-notes,
"Open questions").

## Using the XDF in tunex

The XDFs parse with `@tunex/xdf-parser`. BMS46 tables take their
breakpoints from the binary (`mmedaddress` on the X/Y axes), which
TunerPro supports. The tunex table editor currently only renders
label/`embedinfo` axes, so it needs axis-from-binary support before these
tables show proper row/column headers. Data cells and MATH scaling work
today.
