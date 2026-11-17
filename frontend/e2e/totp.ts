import { createHmac } from 'node:crypto'

const ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
const PERIOD = 30

function base32Decode(secret: string): Buffer {
  let bits = ''
  for (const char of secret.replace(/[\s=]/g, '').toUpperCase()) {
    bits += ALPHABET.indexOf(char).toString(2).padStart(5, '0')
  }
  const bytes: number[] = []
  for (let index = 0; index + 8 <= bits.length; index += 8) {
    bytes.push(parseInt(bits.slice(index, index + 8), 2))
  }
  return Buffer.from(bytes)
}

/**
 * The six-digit code of an authenticator app (RFC 6238, SHA-1, 30 seconds). The API accepts the
 * current step and the ones next to it, but never a step it has already accepted: ask for
 * `stepOffset` 1 to get a code that is newer than the one just used.
 */
export function totp(secret: string, stepOffset = 0, now = Date.now()): string {
  const step = Math.floor(now / 1000 / PERIOD) + stepOffset
  const counter = Buffer.alloc(8)
  counter.writeBigUInt64BE(BigInt(step))
  const digest = createHmac('sha1', base32Decode(secret)).update(counter).digest()
  const offset = digest[digest.length - 1]! & 0x0f
  const value = digest.readUInt32BE(offset) & 0x7fffffff
  return String(value % 1_000_000).padStart(6, '0')
}

/** Milliseconds until the next time step starts. */
export function untilNextStep(now = Date.now()): number {
  return PERIOD * 1000 - (now % (PERIOD * 1000))
}
