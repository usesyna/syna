/** Bars in the wave of a voice message. */
export const BARS = 48

/** How loud each part of a recording is, from 0 to 1 beside its loudest part. */
export function peaksOf(samples: Float32Array, bars = BARS): number[] {
  const size = samples.length / bars
  if (size < 1) return []
  const loudness = Array.from({ length: bars }, (_, bar) => {
    const from = Math.floor(bar * size)
    const to = Math.floor((bar + 1) * size)
    let sum = 0
    for (let at = from; at < to; at++) sum += samples[at]! ** 2
    return Math.sqrt(sum / (to - from))
  })
  const loudest = Math.max(...loudness)
  // The root lifts quiet speech: a wave of one spike and a flat line says little.
  return loudest > 0 ? loudness.map((value) => Math.sqrt(value / loudest)) : loudness
}

/** The wave and the length of a recording, or null when this browser cannot decode it. */
export async function readWave(
  bytes: ArrayBuffer,
): Promise<{ peaks: number[]; duration: number } | null> {
  if (typeof OfflineAudioContext === 'undefined') return null
  try {
    // Decoding takes the buffer away, and the player needs it too.
    const audio = await new OfflineAudioContext(1, 1, 16_000).decodeAudioData(bytes.slice(0))
    return { peaks: peaksOf(audio.getChannelData(0)), duration: audio.duration }
  } catch {
    return null
  }
}

/** 0:07, 12:30. */
export function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds))
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`
}
