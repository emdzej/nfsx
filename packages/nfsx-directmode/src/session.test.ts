import { describe, it, expect } from 'vitest';
import { readFlash, writeFlash, probe } from './session.js';
import { encodeFrame, calcXor } from './ds2.js';
import type { DirectModeTransport } from './transport-interface.js';

/**
 * Fake BMS46: answers IDENT (0x00) and memory reads (0x06) with a
 * deterministic ROM pattern. Records every request (sans XOR, as the
 * session hands it to the transport) so tests can check the wire.
 */
class FakeBms46 implements DirectModeTransport {
  readonly requests: Uint8Array[] = [];
  readonly bauds: number[] = [];
  readonly rom = new Uint8Array(0x40000).map((_, i) => (i * 7 + (i >> 8)) & 0xff);

  async transact(request: Uint8Array): Promise<Uint8Array> {
    this.requests.push(request.slice());
    const [addr, , cmd] = request;
    if (cmd === 0x00) {
      const ident = new TextEncoder().encode('1234567A12345678'.padEnd(42, '0'));
      return encodeFrame(addr, new Uint8Array([0xa0, ...ident]));
    }
    if (cmd === 0x06) {
      const a = (request[4] << 16) | (request[5] << 8) | request[6];
      const n = request[7];
      return encodeFrame(addr, new Uint8Array([0xa0, ...this.rom.subarray(a, a + n)]));
    }
    // Anything else (0x0D, 0x90, 0x91, 0x07 …) — reject like an ECU would.
    return encodeFrame(addr, new Uint8Array([0xb0]));
  }
  async reconfigureBaud(b: number) {
    this.bauds.push(b);
  }
  async setSessionTimeout() {}
}

describe('BMS46 session', () => {
  it('dumps 256 KB with the same wire frames as the reference dumper', async () => {
    const t = new FakeBms46();
    const { variant, image } = await readFlash(
      { iface: t, forceVariant: 'BMS46' },
      { mode: 'full', readBaud: 38400 }, // must be ignored — no baud switch
    );
    expect(variant).toBe('BMS46');
    expect(image).toEqual(t.rom);

    const reads = t.requests.filter((r) => r[2] === 0x06);
    // 2621 × 100 B + 1 × 44 B
    expect(reads).toHaveLength(2622);
    // Reference example frame: 12 09 06 00 00 00 00 64 79
    const first = [...reads[0], calcXor(reads[0])];
    expect(first).toEqual([0x12, 0x09, 0x06, 0x00, 0x00, 0x00, 0x00, 0x64, 0x79]);
    expect(reads.at(-1)![7]).toBe(44);

    // No baud switch, no auth, no programming telegrams.
    expect(t.bauds).toHaveLength(0);
    expect(t.requests.some((r) => [0x91, 0x90, 0x07].includes(r[2]))).toBe(false);
  });

  it('swapBytes returns the 16-bit byte-swapped image', async () => {
    const t = new FakeBms46();
    const { image } = await readFlash(
      { iface: t, forceVariant: 'BMS46' },
      { mode: 'full', swapBytes: true },
    );
    expect(image[0]).toBe(t.rom[1]);
    expect(image[1]).toBe(t.rom[0]);
  });

  it('rejects calibration mode (no calibration region known)', async () => {
    const t = new FakeBms46();
    await expect(
      readFlash({ iface: t, forceVariant: 'BMS46' }, { mode: 'calibration' }),
    ).rejects.toThrow(/use full mode/);
    expect(t.requests.some((r) => r[2] === 0x06)).toBe(false);
  });

  it('refuses to write without touching the bus', async () => {
    const t = new FakeBms46();
    await expect(
      writeFlash(new Uint8Array(0x40000), { iface: t, forceVariant: 'BMS46' }, { mode: 'full' }),
    ).rejects.toThrow(/read-only/);
    expect(t.requests).toHaveLength(0);
  });

  it('probe with forced variant reports BMS46', async () => {
    const r = await probe({ iface: new FakeBms46(), forceVariant: 'BMS46' });
    expect(r.variant).toBe('BMS46');
    expect(r.ident.hwNumber).toBe('1234567');
  });
});
