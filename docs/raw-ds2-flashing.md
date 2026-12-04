# Flashing using raw DS2 protocol

Wire-level specification for talking to BMW E36 / E39 / E46 / E53-era control
units over a K+DCAN cable.

DS2 is a framing protocol: the same `[ADDR] [LEN] [CMD] [DATA…] [XOR]` envelope
is used to address every BMW K-line ECU. What varies is *which CMD values
each ECU implements* — IDENT and memory-read work almost everywhere, while
the flash erase / program / verify commands are recognised only by
programmable engine and transmission ECUs (MS43, MS45 / MSS54, GS20, and
close relatives).

The document is organised as:

1. **§1 — DS2 framing.** The universal envelope, baud handling, half-duplex
   echo, retry semantics, status codes. Applies to every ECU on the bus.
2. **§2 — Broadly-supported DS2 commands.** Identity (`0x00`), memory read
   (`0x06`), capability/hardware-reference query (`0x0D`) — most DS2 ECUs
   respond to these.
3. **§3 — DS2 commands for programmable engine / transmission ECUs.**
   SEED/KEY auth (`0x90`), flash erase / write / verify (`0x07 0x06 / 0x02
   / 0x0F`). These are still DS2 frames — they're just commands that only
   the MS-family ECUs (and a few related programmables) implement.

A reader who only needs to list a cluster's identity needs §1 and §2.1. A
reader implementing a full flash needs all three sections.

---

# §1 — DS2 framing (universal)

## 1.1 Physical / serial layer

| Parameter | Value |
|---|---|
| Cable | USB ↔ K-line (K+DCAN family) |
| Baud rate (default) | **9 600** |
| Data bits | 8 |
| Parity | Even |
| Stop bits | 1 |
| Handshake | None |
| DTR / RTS | Not asserted |
| Read timeout | 1 000 ms |
| Write timeout | 1 000 ms |

K-line is half-duplex — every transmitted byte echoes back on the receive
side. The host MUST consume and validate this echo before accepting the
ECU response (see §1.4).

## 1.2 Frame format

Every telegram in either direction has the shape:

```
[ADDR] [LEN] [CMD] [DATA…] [XOR]
```

| Field | Width | Purpose |
|---|---|---|
| `ADDR` | 1 byte | Target ECU address (e.g. `0x12` engine, `0x32` transmission, `0x80` cluster on some chassis) |
| `LEN` | 1 byte | **Total** frame length on the wire — `ADDR` + `LEN` + `CMD` + `DATA…` + `XOR`. For an IDENT request `[ADDR][04][00][XOR]`, `LEN = 0x04` because the whole frame is 4 bytes. |
| `CMD` | 1 byte | Command byte — see §2 / §3 |
| `DATA…` | 0–N bytes | Command-specific payload |
| `XOR` | 1 byte | XOR of every byte in the frame from offset 0 (`ADDR`) through the last `DATA` byte, **inclusive of `ADDR`** and not including the XOR position itself. |

Confirmed against the EdiabasLib K+DCAN reference (`ediabasx/packages/
interface-serial/src/kdcan/ds2.ts` — `calcChecksumXor(request, 0,
request.length)` XORs from offset 0 onwards, including the `ADDR` byte).

## 1.3 Baud-rate switching

Five baud rates are switchable mid-session via a 5-byte command sent at
the current baud, after which both ends switch to the new rate:

| New baud | Telegram (hex) |
|---|---|
| 9 600 (default) | `91 00 25 80 01` |
| 19 200 | `91 00 4B 00 01` |
| 38 400 | `91 00 96 00 01` |
| 62 500 | `91 00 F4 24 01` |
| 125 000 | `91 01 E8 48 01` |

A variant table exists where the trailing byte is `0x00` instead of `0x01`
— used by an earlier ECU/protocol generation. Implementations supporting
multiple chassis families should expose both variants.

These telegrams are wrapped in DS2 frames in the normal way (with `ADDR`
of the target ECU and an `XOR` checksum); the table above shows only the
distinctive payload.

## 1.4 Half-duplex echo handling

Each transmitted frame's bytes reappear immediately on the receive line.
The canonical read flow per transaction is:

1. Write `N` bytes (the full request frame) to the K-line.
2. Read `N` bytes. These are the byte-for-byte echo of the request;
   verify equality.
3. Read 2 more bytes — `ADDR` and `LEN` of the response.
4. `LEN` is the total response frame length. We already have 2 bytes
   (`ADDR` + `LEN`), so read `LEN - 2` more bytes to complete the frame.
5. Verify the response's `XOR` checksum (XOR over offsets `0..LEN-2`
   should equal byte `LEN-1`).

If the echo does not match the transmitted bytes, the line is corrupted
or another ECU is asserting — abort the transaction.

## 1.5 Retry policy

Recommended at the transaction layer (all command classes below):

| Operation class | Attempts | Backoff |
|---|---|---|
| Single-shot requests (identity, memory read, …) | 8 | `30 × attempt` ms (0, 30, 60, 90, …) |
| Erase | 1 (no retry — avoid re-issuing mid-operation) | 60 s timeout |
| Long-running "pending" polling (erase, verify) | unbounded — driven by timeout or cancel | 10–30 ms between polls |

A retry should fire on any transport-layer failure (timeout, framing
error, echo mismatch, short frame). Status byte `0xA1` ("pending",
§1.6) is **not** an error — the same request is re-sent, but doesn't
count against the attempt budget. A non-OK status (other than `0xA1`)
aborts immediately without further retries.

## 1.6 Response status byte

For any command, the response's `DATA[0]` (i.e. the byte at position 2 in
the full response frame, counting from `ADDR=0`) carries a status code:

| Value | Meaning |
|---|---|
| `0xA0` | OKAY — operation complete, response valid |
| `0xA1` | Pending — re-issue the same request after a short delay |
| `0xB0` | Generic transport error from the ECU side |
| `0xC0` | Checksum or framing error in the host's request |

Any other value indicates a protocol-level malformed response.

---

# §2 — DS2 standard diagnostic commands

These work on most BMW DS2 ECUs (cluster, body modules, IKE, ABS, engine,
transmission, …). The exact set each ECU supports — and the layout of
the response payload — varies per ECU.

## 2.1 IDENT (`CMD = 0x00`)

Returns the ECU's identity block — HWNR, software part number, coding
index, diagnostic index, build date, supplier, programming counter, etc.
Universal across DS2 ECUs.

### Request

```
[ADDR] [0x04] [0x00] [XOR]
```

### Response

```
[ADDR] [LEN] [0xA0] [identity_data…] [XOR]
```

`LEN` is variable per ECU — typical engine response is ~46 bytes; cluster
~24 bytes. The data layout is per-ECU and the response needs to be parsed
against documented identity-field offsets for that ECU.

Verified across the three target HWNRs (all use `CMD = 0x00`):
- MS42 (HWNR 1430844): TX `[0x12] [0x04] [0x00] [XOR]`
- MS43 (HWNR 7545150): TX `[0x12] [0x04] [0x00] [XOR]`
- GS20 (HWNR 7544721): TX `[0x32] [0x04] [0x00] [XOR]`

## 2.2 Memory read (`CMD = 0x06`)

Reads raw bytes from the ECU's memory. Supported by most DS2 ECUs for
diagnostic purposes; some ECUs gate certain regions behind authentication
(see §3.2). For the engine / transmission ECU families covered here,
unrestricted reads work without authentication.

### Request (4-byte addressing)

```
[ADDR] [0x09] [0x06] [SEG] [A_HI] [A_MID] [A_LO] [SIZE] [XOR]
```

- `SEG`: segment selector byte (e.g. `0x00` for addresses ≥ 0x10000)
- 24-bit big-endian address within the segment
- `SIZE`: 1 byte, number of bytes to fetch. Bounded by the ECU's
  read block-size limit (see §3.7).
- `LEN = 9` (fixed — the request is always 9 bytes on the wire)

4-byte addressing is required for MS42-class ECUs to reach high flash.
3-byte addressing (`[ADDR] [0x08] [0x06] [A_HI] [A_MID] [A_LO] [SIZE]
[XOR]`) only covers the low 32 KB; addresses above that return status
`0xB0`. Verified empirically: `12 09 06 00 04 80 00 10` succeeds;
`12 08 06 04 80 00 10` returns `0xB0`.

GS20 and MS43 also accept 4-byte addressing (with `SEG = 0x00`).
Using 4-byte unconditionally is safe across all three targets.

### Response

```
[ADDR] [SIZE+4] [0xA0] [DATA_0 … DATA_(SIZE-1)] [XOR]
```

- `LEN == SIZE + 4` (strict). If the ECU returns a frame whose declared
  length disagrees with the requested size, the response is malformed.
- No "pending" state — the ECU returns the requested bytes immediately or
  the transaction fails.

For a full firmware dump, the host iterates over the ECU's flash address
range in chunks of `SIZE`; see §3.7 for the typical region layout on the
MS-family ECUs.

## 2.3 Capability / hardware-reference query (`CMD = 0x0D`)

A second meta-query supported by most DS2 ECUs. The interpretation of the
response is **ECU-dependent**:

- On MS42 / MS43 engine ECUs **in programming context** (after
  authentication, see §3.2) the same command returns the maximum flash
  block size the ECU will accept on a single `0x07 0x02` write.
  Block-size byte is at response offset 3, with the convention
  `block_size = response[3] > 9 ? response[3] - 9 : response[3]`.
- On GS20 (and engine ECUs in diagnostic context) the same command
  returns a hardware-reference identity block — software-control-unit
  code, project number, status flags, programming counter.

### Request

```
[ADDR] [0x04] [0x0D] [XOR]
```

### Response

```
[ADDR] [LEN] [0xA0] [ecu-specific data…] [XOR]
```

ECUs vary in how much data they return. Real-bench observations on
HWNR 7544721 (GS20) at the time of writing showed an ECU advertising
`LEN = 0x4C` (76 bytes) but only transmitting 58 bytes on the wire — this
is the canonical "short tail" case for this command. The correct parser
either reads up to the LEN declared and tolerates short reads at the
caller, or knows the ECU-specific fixed expected length from documented
metadata. The DS2 framing layer's strict-LEN semantics will reject this
transaction.

---

# §3 — DS2 commands for programmable engine / transmission ECUs

The commands below — SEED/KEY authentication, flash erase / program /
verify — are regular DS2 frames using the §1 envelope. They differ from
§2's commands only in *which ECUs implement them*: programmable engine
ECUs in the MS42 / MS43 / MS45 (MSS54) family and close relatives respond
to these. Other DS2 ECUs (cluster, body modules, ABS, airbag, …) don't
understand them and either silently ignore the request or return an error
status — sending these CMD values to the wrong ECU class is harmless,
just useless.

> **Programmable ECUs covered by this section.** Verified on the
> following targets — all use the same DS2 command set described
> below; only addresses and memory layouts differ (see §5).
>
> | HWNR | DS2 address | ECU |
> |---|---|---|
> | 7544721 | `0x32` | GS20 transmission. Real-bench flash succeeded (~440 KB pushed, drained). |
> | 1430844 | `0x12` | MS42 engine. |
> | 7545150 | `0x12` | MS43 engine (E46 M54 family). |

## 3.1 Authentication required

All commands in §§3.3–3.5 (erase, write, verify) require a successful
SEED/KEY exchange (§3.2) earlier in the same session. Memory reads (§2.2)
do **not** require authentication on these ECUs.

A session lasts until either disconnect or the ECU's idle timeout fires
(seconds). Reconnecting requires a new SEED/KEY exchange.

## 3.2 SEED/KEY authentication

> **Earlier versions of this document were wrong** on three counts:
> they prepended a `0x07` programming-prefix to the SEED/KEY payloads
> (the ECU rejects this), they specified `0x91` as the key-submit
> opcode (the actual opcode is `0x90`, same as the seed request — the
> ECU disambiguates by payload shape), and the key-derivation indices
> were payload-relative rather than frame-relative. All three are
> corrected below.

### Step 1 — Request seed (`CMD = 0x90`)

```
[ADDR] [0x08] [0x90] [0x42] [0x4D] [0x57] [NONCE] [XOR]
```

- `LEN = 8` total frame
- Command byte `0x90`
- Three fixed bytes spelling `BMW` in ASCII
- `NONCE`: one random byte in the range **1..23 inclusive**. Values
  outside this range produce undefined behaviour (the ECU may derive
  a different key, causing silent auth failure).
- **NO** `0x07` programming-prefix — the payload is just the 5 bytes
  shown after `[ADDR][LEN]`.

### Step 2 — Receive seed material

```
[ADDR] [0x2E] [0xA0] [seed_0 … seed_42] [XOR]
```

- `LEN = 46` (`0x2E`)
- 43 bytes of seed material at frame positions `[3..45]`
- If `LEN == 5` instead, authentication is already unlocked for this
  session — skip to Step 4.

### Step 3 — Derive the key

The 4-byte key is computed from the **full received frame** and the
nonce. For `i ∈ {0, 1, 2, 3}`:

```
key[i] = ( frame[(nonce + i) mod frame[1]]
         + frame[18 + i]
         + frame[41 + i] ) mod 256
```

`frame[k]` is the `k`-th byte of the **full received DS2 frame**:
`frame[0] = ADDR`, `frame[1] = LEN = 0x2E` (also the wrap modulus),
`frame[2] = STATUS = 0xA0`, `frame[3]…` = seed material, `frame[45] = XOR`.

The first term wraps modulo the LEN byte, yielding a cyclic index into
the response bytes. Arithmetic is unsigned 8-bit addition with implicit
truncation.

### Step 4 — Submit the key

```
[ADDR] [0x08] [0x90] [KEY_0] [KEY_1] [KEY_2] [KEY_3] [XOR]
```

- `LEN = 8`
- Command byte is **`0x90`** — the **same** opcode as the seed request,
  not `0x91`. The ECU distinguishes seed-request from key-submit by the
  payload pattern (BMW magic vs raw key bytes).

Response on success: `[ADDR] [0x05] [0xA0] [SBYTE_3] [XOR]`. Any status
other than `0xA0` means authentication failed; the ECU may impose a
back-off before accepting another attempt.

## 3.3 Erase (`CMD = 0x07 0x06`)

Erases a single flash **sector** identified by its start address. The
ECU/chip itself defines sector boundaries (AM29F400 has 11 sectors of
mixed 4 KB/8 KB/32 KB/64 KB).

> **Earlier versions of this document specified a start+end address
> pair (9-byte payload). That was wrong** — the actual erase request
> takes only a 3-byte start address (6-byte payload).

### Request

```
[ADDR] [0x08] [0x07] [0x06] [A_HI] [A_MID] [A_LO] [0x00] [XOR]
```

- `LEN = 8`
- 24-bit big-endian sector-start address
- Reserved trailing byte `0x00`

### Response

```
[ADDR] [0x09] [STATUS] [...] [RESULT] [XOR]
```

- `STATUS = 0xA0` and `RESULT (= response[8]) = 0x01` ⇒ success
- `STATUS = 0xA1` ⇒ pending — re-issue the same request after ~10 ms

Erase typically completes within a few seconds; expect multiple `0xA1`
polling rounds.

## 3.4 Flash write (`CMD = 0x07 0x02`)

Writes one block. The caller iterates over the firmware image.

### Request

```
[ADDR] [LEN] [0x07] [0x02] [A_HI] [A_MID] [A_LO] [SIZE] [DATA_0 … DATA_(SIZE-1)] [XOR]
```

- 24-bit big-endian destination address
- `SIZE`: 1 byte, ≤ per-variant block size (§3.7)
- `LEN = SIZE + 7`

### Response

```
[ADDR] [LEN] [0xA0] [...] [RESULT = 0x01] [XOR]
```

### 3.4.1 `0xFF` skip optimisation

The write loop SHOULD skip over runs of `0xFF` bytes in the source image
— freshly erased flash is already `0xFF`. The address counter still
advances over skipped bytes; the ECU assumes any address it isn't sent
keeps its erased value.

- If the next 2 source bytes are `0xFF 0xFF`, advance the address by 2
  and don't include them in this block.
- If the *trailing* bytes of an already-formed block are `0xFF 0xFF`,
  strip them and reduce `SIZE`. The ECU pads up to the declared `SIZE`
  with the erase pattern internally.

When trailing bytes are stripped, the next block's destination address
must still account for the stripped bytes (address += original block
length, not trimmed length).

## 3.5 Poll / verify (`CMD = 0x07 0x0F`)

Poll the programming state machine — used between erase + write
operations to wait for the previous step to finish, and on the final
sector to confirm the whole sequence committed. Two flavours: a loose
poll (status-only) used between operations, and a strict poll (also
checks the op-result byte) used to confirm the final commit.

### Request

```
[ADDR] [0x08] [0x07] [0x0F] [A_HI] [A_MID] [A_LO] [0x00] [XOR]
```

### Response

```
[ADDR] [LEN] [STATUS] [...] [RESULT] [XOR]
```

- `STATUS = 0xA1` ⇒ **pending** — re-issue after ~30 ms
- `STATUS = 0xA0` AND `RESULT = 0x01` ⇒ **passed**
- `STATUS = 0xA0` AND `RESULT ≠ 0x01` ⇒ **failed** (operation-specific
  error code at frame offset 8, see §3.7)
- `STATUS = 0xA2` ⇒ permanent fail (don't retry)
- `STATUS = 0xB0` ⇒ frame error

### Loose vs strict polling

upstream tooling dispatches two variants:

- **Loose** (between operations) — only checks that STATUS is not
  pending. Used after every erase and after every region's writes,
  except the last.
- **Strict** (final check) — also verifies `RESULT == 0x01`. Used on
  the last sector to assert the whole flash operation committed.

The ECU computes its own integrity check internally; the response
carries only pass/fail at frame offset 8, not a CRC value. For
byte-for-byte verification, the host should also read back the region
via §2.2 and compare against the source image.

There is no hard limit on polling iterations — the host should rely on
a cancellation token or wall-clock timeout to bound the operation.

### Per-region sequence

Each `(erase + write)` region pair follows this sequence:

```
pollLoose(sector.start)
erase(sector.start)
pollLoose(sector.start)
write region data (skipping 0xFF pairs)
pollLoose(sector.start)        ← if not the last region
pollStrict(sector.start)       ← if this IS the last region
```


## 3.6 Disconnect

No explicit "leave programming session" telegram is required. The
recommended sequence on completion (or error) is:

1. Optionally restore the baud rate to 9 600 if it was switched higher
   during programming.
2. Close the serial port.

The ECU drops the session after its idle timeout and resumes normal
operation. If a programming session was interrupted mid-erase or
mid-write, the ECU's "valid firmware" flag is cleared and only the
bootloader will respond on the next connection — a new full flash is
required to recover.

## 3.7 Per-variant parameters

### Block size (read §2.2 and write §3.4)

Read and write block sizes differ. The read block size is the max
`SIZE` in a `CMD 0x06` memory-read request; the write block size is
the max data payload in a `CMD 0x07 0x02` write request. Exceeding
either cap returns DS2 status `0xB0`.

| ECU variant | Read block size | Write block size | Protocol class |
|---|---|---|---|
| MS42 / MS43 engine | 123 | 118 | `p` (small-memory) |
| GS20 transmission | 251 | 246 | `r` (high-capacity TCU) |

Verified against the upstream tooling's base-class constructor:
3rd argument = read block size, 4th argument = write block size.

### Memory layout (full firmware dump)

Per-variant region tables are in §5. Each variant has distinct address
ranges, erase addresses, and BIN-file offset mappings — there is no
single "generic" layout.

### Operation result byte (response offset 8, where applicable)

For erase / write / verify the operation outcome is carried at frame
offset 8. Convention:

| Value | Meaning |
|---|---|
| `0x01` | Success |
| `0x02` | Address out of range |
| `0x03` | Flash not erased before write |
| `0x04` | Voltage out of spec |
| `0x05` | Write verify failed |
| `0x06` | Protection bit set |
| `0x07` | Erase error |
| `0x08` | Programming error |
| `0x09` | CRC / integrity mismatch |
| `0x0A`–`0x0F` | Reserved / unspecified error |

Treat any non-`0x01` as a fatal error and abort.

---

# §4 — Wire-level flash flow (stage-by-stage)

A complete flash goes through five stages. Each stage below shows the
DS2 telegrams exchanged on the wire — the order they appear, the bytes
sent, the response shape expected. `ADDR` is `0x32` for GS20, `0x12`
for MS42 / MS43; `XOR` is the checksum per §1.2.

## 4.1 PRECHECK — confirm the ECU is on the bus

Read-only. No authentication. Runs in the default diagnostic session.

```
# Identity (§2.1)
TX  [ADDR] 04 00 [XOR]
RX  [ADDR] LEN A0 <identity bytes> [XOR]      ; LEN ≥ 45 on engine ECUs

# Status + hardware reference (§2.3)
TX  [ADDR] 04 0D [XOR]
RX  [ADDR] LEN A0 <status/hwref bytes> [XOR]
```

If either request times out or returns status ≠ `0xA0`, the bus is
quiet or the wrong ECU is connected — abort before doing anything
destructive.

## 4.2 BACKUP — snapshot current flash contents

Memory reads (§2.2) over the regions defined in §5 for the target
HWNR. Loops chunk-by-chunk; `SIZE` per chunk is bounded by the ECU's
reported block-size limit (§4.3.2 — same chunk-size table used in the
write loop).

```
# For each chunk in the regions (4-byte addressing, see §2.2):
TX  [ADDR] 09 06 SEG A_HI A_MID A_LO SIZE [XOR]   ; LEN = 9
RX  [ADDR] (SIZE+4) A0 <SIZE bytes of flash> [XOR]
```

No authentication required. The whole region is read out and saved to
a backup file so a botched flash can be reasoned about post-mortem.

## 4.3 PROGRAM — the flash itself

The single block-of-work stage. Internally it runs sub-steps in this
order:

### 4.3.1 Authenticate (§3.2)

```
# Seed request
TX  [ADDR] 08 90 42 4D 57 NONCE [XOR]          ; NONCE ∈ 1..23
RX  [ADDR] 2E A0 <seed[0..42]> [XOR]            ; LEN = 0x2E (46 bytes)

# Derive key — see §3.2 step 3 for the algorithm.

# Submit key
TX  [ADDR] 08 90 K0 K1 K2 K3 [XOR]             ; CMD = 0x90 (same as seed)
RX  [ADDR] 05 A0 . [XOR]                        ; LEN = 0x05
```

Until this succeeds, every subsequent `0x07 0x*` command is rejected.

### 4.3.2 Negotiate block size

```
TX  [ADDR] 04 0D [XOR]                          ; same CMD as PRECHECK
                                                ; §4.1, but in programming
                                                ; context returns block-size
                                                ; instead of hardware-ref
RX  [ADDR] LEN A0 <block size bytes> [XOR]
```

The ECU reports the max payload per `0x07 0x02` write — typically
**256** for MS-family and GS20. Subtract 5 for the DS2 wrapper
(`CMD_HI CMD_LO ADDR_HI ADDR_MID ADDR_LO XOR`) to get the usable data
size — typically **246 bytes** per chunk.

### 4.3.3 Erase (§3.3) — one telegram per region

```
# For each region in §5 for this HWNR:
TX  [ADDR] 08 07 06 A_HI A_MID A_LO 00 [XOR]
RX  [ADDR] 09 A0 <...> 01 [XOR]                 ; final result = 0x01

# Erase is slow; the ECU may return A1 (pending) instead of A0.
# Poll by re-issuing the same request every ~10 ms until A0 / 01.
```

### 4.3.4 Write loop (§3.4) — one telegram per chunk

```
# Repeat until all regions are covered. SIZE ≤ block-size limit from §4.3.2.
TX  [ADDR] LEN 07 02 A_HI A_MID A_LO SIZE <SIZE bytes of firmware> [XOR]
                                                ; LEN = SIZE + 7
RX  [ADDR] LEN A0 <...> 01 [XOR]                ; result = 0x01

# Address advances by SIZE per iteration. Runs of 0xFF in the source may
# be skipped (advancing the address without sending the telegram) — see
# §3.4.1.
```

Transient `0xA1` ("pending") responses can appear mid-loop on slower
flash banks. Re-issue the *same* telegram (not a new one with the next
chunk) after ~10 ms until the ECU accepts. Transient
`ERROR_SG_UNBEKANNTES_STATUSBYTE` / framing errors (the ECU was still
committing the previous chunk to NVRAM when our request arrived) get
a 200 ms backoff plus a re-send of the same telegram; otherwise the
chunk's bytes silently fail to land.

### 4.3.5 Finalise / verify (§3.5)

```
TX  [ADDR] 08 07 0F A_HI A_MID A_LO 00 [XOR]    ; start = first region's base
RX  [ADDR] LEN A0 <...> 01 [XOR]

# Verify is slow on big regions; the ECU may return A1 (pending) for
# many polling rounds before A0 / 01.
```

After A0/01 the flash is committed and the ECU's "valid firmware" flag
is asserted.

## 4.4 POSTCHECK — confirm the ECU rebooted correctly

Same wire activity as PRECHECK (§4.1). The ECU should now return the
*new* identity bytes (different software part number, incremented
programming counter, etc.). If the wire still returns the pre-flash
identity, the new image wasn't activated.

## 4.5 DISCONNECT

No telegram. Close the port; the ECU drops the programming session
on idle timeout (seconds). If the flash was interrupted between
§4.3.3 (first erase) and §4.3.5 (verify), the ECU stays in bootloader
mode — only `0x07 0x*` commands respond, the §2 diagnostic commands
return error status. Recovery is a fresh full flash.

---

# §5 — Per-target memory layout

The tables below describe the **sparse address ranges BMW updates
through WinKFP** — that is, the regions present as records in the
`.0PA` archive for each HWNR.

These are not necessarily the only writable regions on the ECU, and
they are not the only way to slice a 512 KB MS-family image: other
third-party tooling accepts a 512 KB BIN but on the wire writes only
hard-coded per-variant region tables, which are *similar* to but not
identical to BMW's `.0PA` slices. The shared pattern across these
approaches is:

- A 24-bit absolute address goes on the wire per write telegram
  (§3.4); the protocol places no limit on what range that may cover.
- In practice the host (BMW or third-party) carves out specific
  ranges and never sends telegrams outside them. Whether the ECU
  itself would reject an out-of-range write is **not established**
  by either implementation — neither tool tries it.
- The trailing `0xFF` skip optimisation in §3.4.1 makes the wire
  cost proportional to the *non-erased* content of those regions,
  not their nominal byte count.

When writing only the BMW-supplied calibration / program slices, the
write loop walks the regions below sequentially. Going outside them
isn't a protocol violation per se; it's just an address space neither
known flasher exercises.

## 5.1 GS20 transmission (HWNR 7544721)

DS2 address: `0x32`. Read block size: 251. Write block size: 246.
BIN size: 512 KB (0x80000). Protocol class: `r` (high-capacity TCU).
Ident key: `G2210_`.

### Full-flash WRITE regions

| # | ECU start | ECU end | BIN offset | Size | Notes |
|---|---|---|---|---|---|
| 1 | `0xA0000` | `0xDFFFF` | `0x20000` | 256 KB | data (erase @ `0xA0000`) |
| 2 | `0x90000` | `0x9FFFF` | `0x10000` | 64 KB | program (erase @ `0x90000`) |
| | | | | **320 KB** | total |

Two erase operations: one at `0xA0000`, one at `0x90000`. Write order
matches the region table above (data first, then program).

### Calibration-only WRITE regions

| # | ECU start | ECU end | BIN offset | Size |
|---|---|---|---|---|
| 1 | `0x90000` | `0x9FFFF` | `0x10000` | 64 KB |

`nfsx directmode write --mode calibration` uses this single region.

### BIN-file mapping

512 KB BIN layout:

- BIN `0x10000–0x1FFFF` → ECU `0x90000–0x9FFFF` (64 KB program)
- BIN `0x20000–0x5FFFF` → ECU `0xA0000–0xDFFFF` (256 KB data)
- BIN `0x00000–0x0FFFF` and `0x60000–0x7FFFF` are header / padding

Real-bench evidence: ~440 KB pushed over ~1,900 iterator calls (≈ 246
bytes per call), iterator drained, ECU returned to normal operation
post-flash.

## 5.2 MS42 engine (HWNR 1430844)

DS2 address: `0x12`. Read block size: 123. Write block size: 118.
BIN size: 512 KB (0x80000). Protocol class: `p` (small-memory).
Ident key: `111011`.

### Full-flash WRITE regions

| # | ECU start | ECU end | BIN offset | Erase addr | Size | Notes |
|---|---|---|---|---|---|---|
| 1 | `0x11000` | `0x3FFFF` | `0x11000` | `0x11000` | 192 KB | lower program |
| 2 | `0x5002C` | `0x7FFFF` | `0x5002C` | `0x11000` | ~192 KB | upper program (skips 0x2C header) |
| 3 | `0x48000` | `0x4FFEF` | `0x48000` | `0x48000` | 32 KB - 16 | calibration (skips CRC trailer) |

Regions 1 and 2 share a single erase at `0x11000` — that one
`0x07 0x06` command wipes everything between the bootloader and the
cal block. Do NOT issue a second erase between them or the data from
region 1 is destroyed.

### Calibration-only WRITE regions

| # | ECU start | ECU end | BIN offset | Size |
|---|---|---|---|---|
| 1 | `0x48000` | `0x4FFEF` | `0x48000` | 32 KB - 16 |

Last 16 bytes (`0x4FFF0–0x4FFFF`) are the calibration CRC trailer —
read-only, never written.

### Full-flash READ regions

| # | ECU start | ECU end | BIN offset | Size | Notes |
|---|---|---|---|---|---|
| 1 | `0x00000` | `0x0BFFF` | `0x00000` | 48 KB | C167 internal flash (bootloader, read-only) |
| 2 | `0x11000` | `0x3FFFF` | `0x11000` | 192 KB | lower program |
| 3 | `0x48000` | `0x4FFFF` | `0x48000` | 32 KB | calibration (includes trailer) |
| 4 | `0x50000` | `0x7FFFF` | `0x50000` | 192 KB | upper program (includes header) |

## 5.3 MS43 engine (HWNR 7545150)

DS2 address: `0x12`. Read block size: 123. Write block size: 118.
BIN size: 512 KB (0x80000). Protocol class: `p` (small-memory).
Ident key: `111430`.

### Full-flash WRITE regions

| # | ECU start | ECU end | BIN offset | Size | Notes |
|---|---|---|---|---|---|
| 1 | `0x90000` | `0xEFFEF` | `0x10000` | ~384 KB - 16 | program (erase @ `0x90000`) |
| 2 | `0x70000` | `0x7FFEE` | `0x70000` | 64 KB - 17 | calibration (erase @ `0x70000`) |

ECU addresses use an `0x80000` offset from BIN addresses for the
program region: ECU `0x90000` maps to BIN `0x10000`. The C167 hardware
applies a high-byte translation (`0x9→0x1`, `0xA→0x2`, …, `0xE→0x6`).
Calibration at `0x70000` maps 1:1.

Write stops 16–17 bytes short of each region boundary to spare the
read-only checksum trailers (`0xEFFF0–0xEFFFF` program trailer,
`0x7FFEF–0x7FFFF` calibration trailer).

### Calibration-only WRITE regions

| # | ECU start | ECU end | BIN offset | Size |
|---|---|---|---|---|
| 1 | `0x70000` | `0x7FFEE` | `0x70000` | 64 KB - 17 |

### Full-flash READ regions

| # | ECU start | ECU end | BIN offset | Size | Notes |
|---|---|---|---|---|---|
| 1 | `0x00000` | `0x0BFFF` | `0x00000` | 48 KB | bootloader (read-only) |
| 2 | `0x90000` | `0xEFFFF` | `0x10000` | 384 KB | program (includes trailer) |
| 3 | `0x70000` | `0x7FFFF` | `0x70000` | 64 KB | calibration (includes trailer) |

## 5.4 MS-family firmware checksums

A modified MS42 / MS43 firmware image must have its internal
checksums recomputed before it goes on the wire, or the bootloader's
post-write integrity check rejects the image and the ECU will not
boot the new firmware. (BMW's own `.0PA` archives already carry valid
checksums; this only matters when authoring a modified image or
flashing a tuner-supplied BIN.)

### Algorithm

**CRC-16/CCITT**, polynomial `0x1021` (stored in code as the
bit-reversed constant `0xA001`). Standard byte-wise table CRC; no
final XOR.

The flasher does not embed any fixed seed — for each checksum, the
*seed value* is itself stored in the BIN at a fixed offset, along
with the input range (start / end addresses, also stored in the BIN).
This is what lets a single algorithm cover several non-contiguous
regions parameterised by the firmware header itself.

### MS42 (HWNR 1430844) — three checksums

| # | Result @ | Input range @ | Seed @ | Covers |
|---|---|---|---|---|
| 1 | `0x3C24` (u16) | `0x3C28` (u32 start), `0x3C2C` (u32 end) | `0x3FF6` (u16) | main calibration block |
| 2 | header-driven  | header-driven | header-driven | calibration index table (looped) |
| 3 | header-driven  | header-driven | header-driven | per-table data blocks (looped) |

Checksum #1 has fully fixed metadata offsets and is fully specified
above. Checksums #2 and #3 read their parameters from offsets that
themselves vary by variant — they walk a table of `(start, end,
result_offset)` triples elsewhere in the header.

For checksum #1 the dword reads are stored as two little-endian
u16s side by side:

```
start = (read_u16_le(0x3C2A) << 16) | read_u16_le(0x3C28)
end   = (read_u16_le(0x3C2E) << 16) | read_u16_le(0x3C2C)
seed  =  read_u16_le(0x3FF6)
crc   = crc16_ccitt(image[start..=end], seed)
write_u16_le(0x3C24, crc)
```

### MS43 (HWNR 7545150) — six checksums (3 CRC-16 + 3 addition-32)

MS43 is more complex than MS42. It has three CRC-16/CCITT checksums
and three 32-bit addition checksums (full reference:
<https://ms43-wiki.bimmerz.app/layout/checksums>):

| # | Name | Kind | Result @ | Notes |
|---|---|---|---|---|
| 1 | Boot | CRC-16 | `0x3C24` (u16) | Same layout as MS42 Boot (shared) |
| 2 | Program | CRC-16 | `0x6FDE0` (u16) | Inline metadata: count + region table at `0x6FDE2`; seed pointer at `0x6ED42` |
| 3 | Calibration | CRC-16 | `0x73FE0` (u16) | Inline metadata at `0x73FE2`; seed pointer at `0x6ED9A` (fallback: `0x7000C`) |
| 4 | Program (add) | add-32 | `0x6FDAE` (u32) | Initial accumulator at `0x6FDB2`; 2-region table at `0x6FDBE` |
| 5 | Calibration (add) | add-32 | `0x72FFC` (u32) | Initial accumulator at `0x6FDB8`; 2-region table at `0x6FDCE` |
| 6 | Boot block (add) | add-32 | `0xBFF8` (u32) | Fixed: initial 0, u16 LE word sum over `0x8000–0xBFF7` (second boot block). Skipped when the block is blank (not read). Only matters for images that change the boot sector (bootmode) |

**Ordering:** recompute the addition checksums before the CRC-16s.
Strictly, only #5 matters: its result (`0x72FFC`) sits inside the
Calibration CRC range. The #4 result (`0x6FDAE`) and #6 (`0xBFF8`) lie
outside every CRC range.

Region addresses in the MS43 metadata use ECU bus addresses (e.g.
`0x90000`). To get BIN offsets, a high-byte translation applies:
upper-word `0x9→0x1`, `0xA→0x2`, …, `0xE→0x6`. Upper-word `0x7`
stays `0x7` (calibration; no shift).

The add-32 algorithm: `initial_accumulator + sum_u16_LE(region_0) +
sum_u16_LE(region_1)`, all mod 2^32. Each add-32 checksum covers
two small sub-regions of the program / calibration block.

### GS20 (HWNR 7544721)

Checksum scheme for the GS20 transmission firmware is unverified.
The ~32 bytes of non-program data between region boundaries in the
`.0PA` record stream may carry a similar CRC.

---

# §6 — Implementation notes & gotchas

1. **Checksum scope: ADDR is INCLUDED.** XOR runs over every byte
   from offset 0 (`ADDR`) through the last data byte, not just `LEN`
   onwards. EdiabasLib's K+DCAN transport
   (`ediabasx/packages/interface-serial/src/kdcan/ds2.ts`'s
   `calcChecksumXor(request, 0, request.length)`) starts at offset 0;
   implementations that skip `ADDR` get every transaction rejected.

2. **LEN counts the whole frame, including ADDR.** A 4-byte IDENT
   request `[ADDR][04][00][XOR]` has `LEN = 0x04` — i.e. `LEN` equals
   the total number of bytes on the wire, not "LEN onwards". A memory
   read response carrying `N` data bytes has `LEN = N + 4` (ADDR +
   LEN + STATUS + data + XOR = N + 4).

3. **Two-stage receive.** Each response involves two distinct serial
   reads: first `N` bytes for the echo of our transmitted request,
   then the response's `ADDR` + `LEN` (2 bytes), then `LEN - 2` more
   bytes for the rest of the frame. Trying to read one large chunk
   doesn't work — the response `LEN` isn't known until ADDR+LEN have
   been read.

4. **Strict response length.** For memory reads, `LEN == SIZE + 4` is
   enforced (SIZE data bytes + ADDR + LEN + STATUS + XOR = SIZE + 4);
   for writes / erase / verify, `LEN` matches a fixed value per
   command. Frames whose declared `LEN` byte disagrees with the
   payload that follows are rejected as malformed.

5. **Nonce range 1..23.** The SEED/KEY nonce must be in this inclusive
   range. Zero and values ≥ 24 produce undefined behaviour.

6. **`0xA1` is "pending", not an error.** Status `0xA1` means the
   operation is still in progress. The host re-issues the same request
   after a short delay; this is the *normal* polling pattern for erase
   and verify.

7. **Reads are unauthenticated on MS-family ECUs.** A complete firmware
   backup can be made from a stock ECU without ever performing a
   SEED/KEY exchange. The auth gate only fires on operations that
   *modify* flash. Other ECU families may differ — verify per-target.

8. **`0xFF` skip is a write-side optimisation only.** Memory reads pull
   every byte unconditionally. A read-then-write differ comparing
   source images must include all `0xFF` padding bytes in the source
   representation.

9. **Baud-rate switches are pre-programmed, not negotiated.** The 5-byte
   switch commands in §1.3 are sent at the *current* baud and both ends
   switch on success (`0xA0` response). Mid-programming baud changes
   are uncommon — once an erase / write session is underway, both ends
   typically stay at the chosen rate until disconnect.

10. **No keep-alive during long operations.** The ECU doesn't expect a
    "tester present" heartbeat during erase / write / verify. The host
    just retries the same operation on `0xA1`.

11. **Don't conflate framing with command set.** DS2 (§1) is universal
    BMW K-line framing — every DS2 ECU implements it. Within those
    frames, some CMD values are widely supported (§2 — IDENT, memory
    read), others are only recognised by programmable engine /
    transmission ECUs (§3 — SEED/KEY, erase / write / verify). Same
    framing layer, different per-ECU support for the command bytes.
    Sending `0x90 "BMW" …` to a cluster or body module won't do anything
    useful.

12. **Echo-verify the TX, don't just consume it.** The K-line echoes
    every TX byte back to the host (§1.4). A robust implementation
    reads the echo into a buffer the same length as the TX and
    `memcmp`s it against the TX bytes — a mismatch indicates bus
    contention, wiring fault, or another bus master interfering, all
    of which should abort the transaction rather than be swallowed
    silently. Treat any echo discrepancy as a fatal serial-port error.

13. **Modified firmware images need their checksums recomputed.**
    See §5.4. The ECU's bootloader verifies internal CRCs after a
    write and rejects images that don't match. A flasher that
    accepts a raw BIN must recompute the CRC-16/CCITT(s) over the
    ranges declared in the BIN header and rewrite the result bytes
    before transmitting — there is no negotiation with the ECU
    about this; it's a property of the image itself. Pushing a BIN
    that's been edited without re-CRCing leaves the ECU bricked
    until a known-good image is reflashed.

14. **`.0PA` regions describe BMW's update slices via the DS2 path,
    not the ECU's writable space.** The ranges in §5 mirror what
    WinKFP chooses to write through DS2 (§3.4). Third-party DS2
    flashers use their own (overlapping but not identical) sparse
    region tables baked into the host code. Through bootmode
    the entire 512 KB *is* writable — see `bootmode.md`.

15. **Bootmode flashing is a different protocol entirely.**
    DS2 (§1–§4) is what runs against the ECU's BMW firmware via
    the diagnostic session; "bootmode flashing" is the parallel
    universe where the host injects a custom RAM loader at
    power-on through the MCU's silicon BSL, after which the ECU
    no longer speaks DS2 at all. Don't conflate the two — they
    share neither the framing, nor the auth, nor the address
    table. See `bootmode.md` for full documentation.

---

# Appendix — minimal sequences

## A.1 Read identity from any DS2 ECU

```
1. Open serial port @ 9 600 8E1, no handshake
2. TX  [ADDR] 04 00 [XOR]                              ; IDENT
   RX  [ADDR] LEN A0 ... [XOR]
3. Close serial port.
```

## A.2 Dump firmware from an MS-family ECU

```
1. Open serial port @ 9 600 8E1, no handshake
2. TX  [ADDR] 04 00 [XOR]                              ; IDENT (optional)
   RX  [ADDR] LEN A0 ... [XOR]

3. For each block of the region to dump (4-byte addressing, §2.2):
     TX  [ADDR] 09 06 SEG AH AM AL SIZE [XOR]
     RX  [ADDR] (SIZE+4) A0 DATA[0..SIZE-1] [XOR]
     Append DATA to output buffer; advance address by SIZE.

4. Close serial port.
```

(No authentication required.)

## A.3 Full flash of an MS-family ECU

```
1. Open serial port @ 9 600 8E1, no handshake
2. TX  [ADDR] 04 00 [XOR]                              ; IDENT
   RX  [ADDR] LEN A0 ... [XOR]                         ; LEN ≥ 45

3. TX  [ADDR] 08 90 42 4D 57 NONCE [XOR]               ; seed request
   RX  [ADDR] 2E A0 seed[0..42] [XOR]                  ; NONCE ∈ 1..23

4. Derive KEY[0..3] from seed + NONCE (see §3.2 step 3)

5. TX  [ADDR] 08 90 K0 K1 K2 K3 [XOR]                  ; submit key
   RX  [ADDR] 05 A0 . [XOR]

6. TX  [ADDR] 08 07 06 00 00 00 00 [XOR]               ; erase @ 0x000000
   RX  poll until [ADDR] 09 A0 ... 01 [XOR]

7. For each block in firmware image:
     TX  [ADDR] LEN 07 02 AH AM AL SIZE DATA[0..SIZE-1] [XOR]
     RX  [ADDR] LEN A0 ... 01 [XOR]

8. TX  [ADDR] 08 07 0F 00 00 00 00 [XOR]               ; verify @ 0x000000
   RX  poll until [ADDR] LEN A0 ... 01 [XOR]

9. Close serial port.
```
