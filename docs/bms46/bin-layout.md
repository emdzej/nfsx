# BMS46 binary layout

What lives where in a BMS46 (M43TU, e.g. E46 316i/318i) flash image. This
covers the **`01119700F000*`** program family. The `01119700EF00*` family
uses a different calibration layout; see
[Variant compatibility](#variant-compatibility).

Confidence tags used below:

- **[verified]**: checked against the bytes of every available dump
  and/or the decompiled boot/program code (see
  [research-notes.md](research-notes.md) for method).
- **[inferred]**: consistent with the evidence but not proven.

## 1. Hardware & file basics

| Item | Value | |
|---|---|---|
| CPU | Motorola **MC68336** (CPU32 core, 68k ISA), **big-endian** | [verified] (code disassembles cleanly as 68020/CPU32; SIM watchdog at `0xFFFA27`) |
| Flash | 256 KB (2 Mbit), sector map 16K/8K/8K/32K/64K/64K/64K | [inferred] from region boundaries; matches a bottom-boot `29F200B`-class part |
| RAM | variables at `0xFF82B6–0xFF8956`, stacks at `0xFF8FFF` (boot) / `0xFF9DFF` (app) | [verified] |
| On-chip modules | `0xFFF000+` (SIM `0xFFFA00`, …) | [verified] |
| Address model | ROM is mapped at `0x000000`; **file offset == ROM address** in a full dump | [verified] |
| Other chips (wiki) | Bosch CC770 CAN controller, HIP9010 knock processor | from BMS46-Wiki `notes.c` |

### Dump formats in circulation

| Format | Size | File offset 0 = | Notes |
|---|---|---|---|
| **Full** | 256 KB (`0x40000`) | ROM `0x000000` | What `nfsx directmode read --variant BMS46 -m full` produces |
| **Partial** ("32k") | 32 KB (`0x8000`) | ROM **`0x008010`** | Calibration only; covers `0x8010–0x1000F`. File offset = ROM − `0x8010` [verified: 6 of 7 partial/full pairs are byte-identical at this alignment] |
| **Byte-swapped** | either | — | 16-bit words swapped (`AB CD` → `BA DC`). Recognisable by the ident reading `101179000F00…`. Must be un-swapped before using any address in this document (`tools/bms46_checksum.py <in> --unswap <out>`, or `nfsx … --swap-bytes` when you *want* this layout) |

In about half the known full dumps, **`0x0000–0x7FFF` reads back as all
`FF`**. Either the boot area wasn't readable by the dump tool, or it
wasn't dumped. Treat `FF` there as "unknown", not "erased".

## 2. Memory map

```
0x00000 ┌──────────────────────────────┐
        │ BOOT (16 KB sector)          │ boot vectors, bootloader, CRC routine,
        │                              │ CRC table, boot CRC
0x04000 ├──────────────────────────────┤
        │ 8 KB sector  ┐ NV / adaptive │ contents differ between otherwise
0x06000 ├──────────────┤ data         │ identical ECUs [inferred]
        │ 8 KB sector  ┘              │
0x08000 ├──────────────────────────────┤
        │ CALIBRATION (32 KB sector)   │ ident, Kennung, maps, scalars, trailer
0x10000 ├──────────────────────────────┤
        │ PROGRAM (192 KB, 3×64 KB)    │ app vectors, Kennung, CRC descriptors,
        │                              │ code, sensor tables, program ident
0x40000 └──────────────────────────────┘
```

### 2.1 Boot sector `0x00000–0x03FFF`

| Address | Size | Content | |
|---|---|---|---|
| `0x00000` | 4 | Initial SSP = `0x00FF8FFF` | [verified] |
| `0x00004` | 4 | Initial PC = `0x00000400` | [verified] |
| `0x00400` | … | Boot code entry | [verified] |
| `0x02000–0x035xx` | | Boot logic: program/cal validity checks, flash programming, DS2 handling | [verified] (functions at `0x22E8`, `0x2A70`, `0x3002`, `0x30E8`, `0x314A`, `0x34FA`, `0x3656`) |
| `0x03254` | | CRC-16 inner loop (per byte, services watchdog) | [verified] |
| `0x0314A` | | CRC descriptor walker (see §4) | [verified] |
| `0x03696` | 16 | `"SINGLE BOARD    "`. Compared against program `0x14090` | [verified] |
| `0x036A6` | 16 | `"NO SINGLE BOARD "`. Alternative accepted value | [verified] |
| `0x03D00` | 32 | Boot-only CRC descriptor table (1 record + `FF` terminator) | [verified] |
| `0x03D20` | 512 | CRC-16/ARC lookup table (`0000 C0C1 C181 0140 …`) | [verified] |
| `0x03F42` | 4 | Boot CRC end pointer = `0x00003F46` | [verified] |
| `0x03F46` | 2 | **Boot CRC** (over `0x0000–0x3F45`) | [verified] |
| `0x03F48–0x03FFF` | | Mostly `FF`; a few bytes near `0x3F64` vary per ECU | [inferred: NV data] |
| `0x03FE6` | 3×8 | `"01119700"` ×3 + `0x3FFE` = `0x5AA5` in some dumps. Checked by DS2 handler (wiki `notes.c`) | partially verified |

### 2.2 NV sectors `0x04000–0x07FFF`

Two 8 KB sectors with a small header at `0x4000`
(`00 00 42 AC AA 55 55 AA …`, followed by a list of 32-bit offsets). The
content differs between dumps of the same software. The wiki's "MIL"
modification (`TUNED_…O2AG`) changes **only** this area, which fits
stored fault/readiness or adaptation data being cleared. Not covered by
any CRC. **[inferred]** Don't write it blindly.

### 2.3 Calibration sector `0x08000–0x0FFFF`

| Address | Size | Content | |
|---|---|---|---|
| `0x08000` | 4 | Programming-state marker: `AA55AA55` or `FFFFFFFF` in the wild. Boot code (`0x3002`) treats `AA55FFFF` specially and then writes `AA55` to `0x8002` | [verified code path; meaning inferred] |
| `0x08004–0x0800F` | 12 | `FF` | |
| `0x08010` | 16 | **Calibration ident** (Datenstand), e.g. `01119700F000Q28G`. *Partial dumps start here* | [verified] |
| `0x08020`, `0x08030` | 16 each | Two more copies of the ident | [verified] |
| `0x08040` | 0x38 | **Kennung**: `"BMS EU3 M43 B19 EE  HW  C2  0000SW  F0000000REV0 q28g\r\n\0"`. Compared to the program Kennung at `0x14040` (0x26 or 0x2C bytes depending on a version char) | [verified] |
| `0x08040` | — | **Calibration CRC range start** | [verified] |
| `0x08078` | 12 | `"XXXXXXXXXXXX"`: placeholder field | [inferred: VIN/patch slot] |
| `0x08084–0x080CB` | | Table of RAM pointers (`0x00FFxxxx`) + bytes | [inferred: measurement/snapshot list] |
| `0x080D0–0x08163` | | Byte flags (`0x33`/`0x00` pattern) | [inferred: DTC/feature enable matrix] |
| **`0x08164–0x0AE77`** | ~11 KB | **Map structs**: 236 maps (§3), interleaved with 65 gaps holding scalar constants (1947 bytes total; 1-byte gaps are word-alignment padding) | [verified] |
| `0x0A9E1–0x0AE61` | 1153 | Largest unmapped block (inside the map area) | unknown |
| `0x0AE78–0x0B83F` | ~2.5 KB | `00` padding | [verified] |
| `0x0B840–0x0FFF5` | ~18 KB | `FF`, unused | [verified] |
| `0x0FFF6` | 4 | Cal CRC end pointer = `0x0000FFFA` | [verified] |
| **`0x0FFFA`** | 2 | **Calibration CRC** (over `0x8040–0xFFF9`) | [verified] |
| `0x0FFFC` | 4 | Cal trailer magic `0x0055FFAA` (checked by boot `0x3002`/`0x34FA`) | [verified] |

### 2.4 Program `0x10000–0x3FFFF`

| Address | Size | Content | |
|---|---|---|---|
| `0x10000` | 4 | App SSP = `0x00FF9DFF`. Boot treats `FFFFFFFF` here as "no program" | [verified] |
| `0x10004` | 4 | App PC = `0x00010400` | [verified] |
| `0x10008–0x103FF` | | App exception vector table (mostly `0x00011206` default handler) | [verified] |
| `0x10400` | | App entry | [verified] |
| `0x14000` | 0x30 | `"! Link Time   ! 05.10.1998 17:10 cermet"` | [verified] |
| `0x14030` | 0x50 | `"!   Kennung   ! BMS EU3 M43 B19 EE  HW  C2 …"` (Kennung at `0x14040`) | [verified] |
| `0x14080` | 0x60 | `"!  CondComp   ! SINGLE BOARD  VERSION AUTO  HW-MUSTER-C2  MIT EWS  KEINE VARIANTEN!"` | [verified] |
| `0x14200` | 0x50 | **CRC descriptor table** (4 records + terminator, §4) | [verified] |
| `0x14250–0x1444F` | 512 | Copy of the CRC-16/ARC table | [verified] |
| `0x14450` | 4 | End pointer for program part 1 = `0x00014454` | [verified] |
| `0x14454–0x144CF` | 124 | `FF`, **excluded from the program CRC** | [verified] |
| `0x144D0` | | Code continues | |
| `0x150F2`, `0x15130`, `0x15166` | | Word sensor linearisation tables: `Coolant_Temp`, `Radiator_Temp`, `Engine_IAT` (NTC voltage → °C). **Outside the calibration**, so not in partial dumps | [verified] |
| `0x1335E–0x13FFF` | | `FF` gap | |
| `0x3755C` | 4 | End pointer for program part 2 (`0x00037560`; `0x00037006` on EF00) | [verified] |
| **`0x37560`** | 2 | **Program CRC** | [verified] |
| `0x37562–0x3FCAF` | | `FF`, unused | |
| `0x3FCB0` | 3×12 | Program ident `"01119700F000"` ×3. The cal ident must match it (6 + 2 chars compared) | [verified] |
| `0x3FCD4` | | `"1430940"` repeated: BMW hardware/part number | [inferred] |
| `0x3FFFC` | 4 | Program trailer magic `0x55FFAA00` (boot: "program valid") | [verified] |

## 3. Map structures

The firmware's lookup routines take a pointer to a self-describing struct
in ROM. The struct carries the RAM addresses of its inputs and output, so
the input/output **variable** determines the physical scaling. All
multi-byte fields are big-endian. **[verified]** against the wiki map viewer,
the decompiled lookup routines (`lookup_closest3D`/`lookup_closest2D` in
`notes.c`), and all 239 maps in every F000 dump.

### Byte / Word Map2D (curve)

```
+0   u32   in        RAM address of the input variable (0x00FFxxxx)
+4   u32   out       RAM address the result is written to
+8   u16   n         number of breakpoints
+10  T[n]  axis      breakpoints, ascending        (T = u8 or u16)
+10+n*sizeof(T)  T[n]  data   values
```

### Byte Map3D (map)

```
+0   u32   in_x      RAM address of the row input
+4   u32   in_z      RAM address of the column input
+8   u32   out       RAM address of the result
+12  u8    nx        row count
+13  u8    nz        column count
+14  u8[nx] axis_x   row breakpoints
+14+nx  u8[nz] axis_z  column breakpoints
+14+nx+nz  u8[nx*nz]  data, row-major: data[i*nz + j] = f(axis_x[i], axis_z[j])
```

Interpolation is linear between breakpoints with clamping at the ends;
some 2D curves use a "round-up" (nearest-breakpoint) lookup instead.

**Distinguishing 2D from 3D:** a 3D struct has three leading `0x00FF…`
pointers. In a 2D struct the third long is the `u16 n` plus the first
axis bytes.

### Scaling

`physical = raw * factor + offset`, with `factor`/`offset` taken from the
input or output variable in [`data/variables.json`](data/variables.json).
Some representative scalings:

| Quantity | Raw type | Scaling | Unit |
|---|---|---|---|
| Engine_RPM (map axes) | u8 | `X*40` | rpm |
| Engine_Load | u8 | `X*0.715` | kg/h |
| Ignition advance | u8 | `X*0.75-22.5` | ° |
| Coolant / radiator / IAT temp (byte) | u8 | `X*0.75-48` | °C |
| Temperature (word) | u16 | `X*0.00293-48` | °C |
| Sensor voltage (word ADC) | u16 | `X*0.000084` | V |
| Throttle angle | u8 | `X*0.391` | ° |
| Duty cycles | u8 | `X*0.390625` | % |
| Engine_Torque | u8 | `X*2` | Nm |

Variables named `BYTE_00FFxxxx` / `WORD_00FFxxxx` aren't identified yet;
their maps are exposed raw.

### Inventory

239 maps: 158 Byte 2D, 64 Byte 3D, 17 Word 2D. 236 are in the
calibration sector (`0x8164–0xAE77`) and 3 are in the program. 112 are
named; 127 are identified by address only. See [maps.md](maps.md) for the
full catalogue with addresses, axes, units and partial-dump offsets.

The most tuning-relevant maps, confirmed by diffing community "tuned"
files against stock (only these changed):

| Map | ROM struct | Shape | Axes |
|---|---|---|---|
| `Ignition_Normal` | `0x0A59E` | 16×14 | RPM × Load → ° |
| `Ignition_Knock_Prevention` | `0x0A828` | 16×14 | RPM × Load → ° |
| `Ignition_WOT` | `0x0A51A` | 16×6 | RPM × Load → ° |
| `Ignition_Idle` | `0x0A9B0` | 8×3 | RPM × Load → ° |
| `Injection_Normal` | `0x09454` | 16×12 | RPM × Load → correction (`X-128`) |
| `Injection_WOT` | `0x093B8` | 16 | RPM → correction (`X-128`) |
| `MAF_Correction` | `0x09058` | 12×12 | Airflow × Throttle → raw |
| `Torque` | `0x09AE0` | 11×10 | RPM × Load → Nm |
| `Knock1`…`Knock4` | `0x09E1C` / `0x09E6A` / `0x09EB8` / `0x09F06` | 12×4 each | RPM × Load → raw |

## 4. Checksums

**[verified]**: algorithm taken from the boot code and confirmed against
every dump. The program CRC matches on all 10 full dumps (F000 and EF00),
the calibration CRC on 8 of 10 (the two failures are bad community files,
see §5), and the boot CRC on all 5 dumps that contain the boot sector.

- **Algorithm:** CRC-16/ARC (reflected polynomial `0xA001`, init `0x0000`,
  no final XOR, LSB-first table at `0x3D20`), **stored big-endian**.
- **Descriptor record** (16 bytes, table at `0x14200`; boot fallback
  `0x3D00`; terminated by `id = 0xFF`):

  ```
  +0  u8   id
  +1  u8   group       records with the same group chain one running CRC
  +2  u16  mask        result bitmask (boot 0x6, program 0x5, cal 0x3)
  +4  u32  start
  +8  u32  max_end
  +12 u32  ptr         *(u32*)ptr = V; data covered is start..min(V-1, max_end);
                       the stored CRC word is at V (for the group's last record)
  ```

- **Resulting checks** (F000 family):

| Group | Covered | Stored at |
|---|---|---|
| boot (0) | `0x00000–0x03F45` | `0x03F46` |
| program (1) | `0x10000–0x14453` **+** `0x144D0–0x3755F` (one running CRC) | `0x37560` |
| calibration (3) | `0x08040–0x0FFF9` | `0x0FFFA` |

  The loop processes 16 KB slices and services the watchdog between
  them. The walker returns a bitmask whose cleared bits identify the
  failing region.

- **Practical consequence:** any map edit changes the calibration CRC.
  Recompute it before flashing:

  ```bash
  python3 -I docs/bms46/tools/bms46_checksum.py edited.bin          # verify
  python3 -I docs/bms46/tools/bms46_checksum.py edited.bin --fix    # rewrite
  ```

  The tool handles full and partial dumps and refuses byte-swapped files.

### Other validity checks the boot code performs (`0x3002`, `0x30E8`, `0x34FA`, `0x3656`)

- Program present: `*(u32*)0x10000 != 0xFFFFFFFF` and `*(u32*)0x3FFFC == 0x55FFAA00`.
- Calibration present: `*(u32*)0xFFFC == 0x0055FFAA` (with the `0x8000` marker logic above).
- Compatibility: cal ident `0x8010` vs program ident `0x3FCB0` (first 6 chars, then 2 at +8).
- Kennung: cal `0x8040` vs program `0x14040`; CondComp `0x14090` must equal
  `"SINGLE BOARD"` or `"NO SINGLE BOARD"` from boot `0x3696`/`0x36A6`.

Changing the ident or Kennung bytes will therefore make the cal
"incompatible" even with a correct CRC.

## 5. Variant compatibility

Map layout validated by parsing every struct (valid RAM pointers +
dimensions matching `maps.json`):

| Calibration | Full dump | Partial dump |
|---|---|---|
| `01119700F000O2AG` | 239/239 | 236/236 |
| `01119700F000P2AG` | 239/239 | — |
| `01119700F000P2FG` | 239/239 | — |
| `01119700F000P24I` | — | 236/236 |
| `01119700F000Q22I` (EU2) | 239/239 | 236/236 |
| `01119700F000Q28G` | 239/239 | 236/236 |
| `01119700F000Q2AG` (EU4) | 239/239 | 236/236 |
| `01119700F000Q2CG` | 239/239 | — |
| `01119700F000X28G` | — | 236/236 |
| **`01119700EF00Q20G`** | **14/239** | **11/236** |

The XDFs in [`xdf/`](xdf) apply to every `01119700F000*` calibration and
**not** to `01119700EF00*`.

Known-bad reference files in the community set: `01119700F000Q2CG.bin`
(stock) and `TUNED_01119700F000Q22I.bin` **fail** the calibration CRC, and
`TUNED_PARTIAL_01119700F000Q22I.bin` has its trailer (`0xFFF6–0xFFFF`)
blanked. Don't use them as flashing templates.

## 6. Reading and writing in practice

- **Read:** `nfsx directmode read --variant BMS46 -m full -o dump.bin`
  (DS2 `0x06`, 100-byte chunks, 9600 baud). The output is in natural
  byte order, which is what the XDFs expect.
- **Edit:** TunerPro with `xdf/BMS46_01119700F000_full.xdf` (256 KB) or
  `…_partial.xdf` (32 KB).
- **Fix CRC:** `tools/bms46_checksum.py --fix`.
- **Write:** not implemented in nfsx. No verified erase/program sequence
  exists for BMS46 yet. Writing the calibration would mean erasing the
  32 KB sector at `0x8000`, so a partial (`0x8010`-based) image needs
  the first 16 bytes (`0x8000` marker + `FF` padding) supplied
  separately.
