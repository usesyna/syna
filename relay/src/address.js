import { decode, encode, utf8 } from './bytes.js'

/*
 * The address of a device: which device it is and the key of the one server that may write to
 * it, sealed with a key only the relay has. Nothing is stored: the address itself is the record.
 */

const NAME = utf8('syna push address v1')

async function sealKey(env) {
  const key = decode(env.SEAL_KEY)
  if (key.length !== 32) throw new Error('SEAL_KEY must be 32 bytes in base64url')
  return crypto.subtle.importKey('raw', key, 'AES-GCM', false, ['encrypt', 'decrypt'])
}

// The app asks for another every week it is opened. An address nobody renews ends by itself, also
// when it was copied from the server it was given to.
const LIFE = 60 * 24 * 3600

/** `device`: `{ platform, token, server }`. */
export async function seal(env, device, now = Date.now() / 1000) {
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const sealed = await crypto.subtle.encrypt(
    { name: 'AES-GCM', iv, additionalData: NAME },
    await sealKey(env),
    utf8(JSON.stringify({ ...device, until: Math.floor(now) + LIFE })),
  )
  return encode(new Uint8Array([...iv, ...new Uint8Array(sealed)]))
}

/** The device of an address, or null when it was not made here. `ended`: it was, long ago. */
export async function open(env, address) {
  const key = await sealKey(env)
  try {
    const bytes = decode(address)
    const opened = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: bytes.slice(0, 12), additionalData: NAME },
      key,
      bytes.slice(12),
    )
    const device = JSON.parse(new TextDecoder().decode(opened))
    return { ...device, ended: !(device.until > Date.now() / 1000) }
  } catch {
    return null
  }
}
