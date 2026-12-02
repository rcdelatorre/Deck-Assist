export function calcGateThreshold(sensitivity: number): number {
  const clamped = Math.max(0, Math.min(100, Math.round(sensitivity)));
  return Math.max(5, Math.min(55, Math.round(55 - clamped * 0.5)));
}

export function encodeWav16kBase64(
  chunks: Float32Array[],
  sourceRate: number,
  sensitivity: number = 75
): { base64: string; peak: number; maxWindowLevel: number; peakLevel: number } {
  let total = 0;
  for (const c of chunks) total += c.length;
  const merged = new Float32Array(total);
  let off = 0;
  let peak = 0;
  let maxWindowRms = 0;
  for (const c of chunks) {
    merged.set(c, off);
    off += c.length;
    let sq = 0;
    for (let i = 0; i < c.length; i++) {
      const a = c[i] < 0 ? -c[i] : c[i];
      if (a > peak) peak = a;
      sq += c[i] * c[i];
    }
    const rms = Math.sqrt(sq / Math.max(1, c.length));
    if (rms > maxWindowRms) maxWindowRms = rms;
  }

  let gain = 1.0;
  if (sensitivity > 55 && peak > 0 && peak < 0.61) {
    const maxGain = 1.0 + ((sensitivity - 55) / 45) * 2.5;
    const safeCap = 0.84 / peak;
    gain = Math.min(maxGain, safeCap);
    if (gain < 1.05) gain = 1.0;
  }

  const ratio = sourceRate / 16000;
  const outLen = Math.max(1, Math.floor(merged.length / ratio));
  const buf = new ArrayBuffer(44 + outLen * 2);
  const view = new DataView(buf);
  const writeStr = (pos: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(pos + i, s.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + outLen * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, 16000, true);
  view.setUint32(28, 32000, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, outLen * 2, true);
  let offset = 44;
  for (let i = 0; i < outLen; i++) {
    const sample = (merged[Math.min(merged.length - 1, Math.floor(i * ratio))] || 0) * gain;
    const clamped = Math.max(-1, Math.min(1, sample));
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
    offset += 2;
  }
  const bytes = new Uint8Array(buf);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return {
    base64: btoa(binary),
    peak,
    maxWindowLevel: Math.min(100, Math.round(maxWindowRms * 550)),
    peakLevel: Math.min(100, Math.round(peak * 260)),
  };
}

export function encodePcm16Base64(chunks: Float32Array[], sourceRate: number): string {
  let total = 0;
  for (const c of chunks) total += c.length;
  if (total === 0) return "";
  const merged = new Float32Array(total);
  let off = 0;
  for (const c of chunks) {
    merged.set(c, off);
    off += c.length;
  }
  const ratio = Math.max(0.5, sourceRate / 16000);
  const outLen = Math.max(1, Math.floor(merged.length / ratio));
  const buf = new ArrayBuffer(outLen * 2);
  const view = new DataView(buf);
  for (let i = 0; i < outLen; i++) {
    const sample = merged[Math.min(merged.length - 1, Math.floor(i * ratio))] || 0;
    const clamped = Math.max(-1, Math.min(1, sample));
    view.setInt16(i * 2, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
  }
  const bytes = new Uint8Array(buf);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}
