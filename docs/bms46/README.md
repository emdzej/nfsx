# BMS46 (M43TU DME)

All BMS46 research (memory map, checksums, map catalogue, pinout, DS2 and
flashing protocol, EWS, TunerPro XDFs, `bms46_checksum.py`) lives in the
**BMS46 wiki: <https://bms46-wiki.bimmerz.app>**
([repo](https://github.com/emdzej/bms46-wiki)).

## nfsx support

Read-only, over DS2 `0x06` (based on
[XeTK/BMW-BMS46-Flasher](https://github.com/XeTK/BMW-BMS46-Flasher)):

```bash
nfsx directmode read --variant BMS46 -m full -o dump.bin
```

Writing is not supported yet. The write path is documented in the wiki at
[Flashing](https://bms46-wiki.bimmerz.app/communication/flashing).
