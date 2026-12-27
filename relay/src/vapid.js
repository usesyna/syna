import { decode, parse, utf8 } from './bytes.js'

const P256 = { name: 'ECDSA', namedCurve: 'P-256' }
// RFC 8292: a signature lives 24 hours at most. The rest is for clocks that differ.
const LONGEST = 24 * 3600 + 300

/** The public key of a server, or null when it is not one. */
export async function serverKey(text) {
  try {
    const bytes = decode(text)
    return (
      bytes.length === 65 && (await crypto.subtle.importKey('raw', bytes, P256, false, ['verify']))
    )
  } catch {
    return null
  }
}

/** Whether the header is signed with this key, for this relay and for now (RFC 8292). */
export async function signedBy(header, server, origin, now = Date.now() / 1000) {
  const [, token, key] = /^vapid t=([\w.-]+), ?k=([\w-]+)$/i.exec(header ?? '') ?? []
  if (!token || key !== server) return false
  try {
    const [head, claims, signature] = token.split('.')
    const { aud, exp } = parse(claims)
    if (parse(head).alg !== 'ES256' || aud !== origin) return false
    if (typeof exp !== 'number' || exp < now || exp > now + LONGEST) return false
    return await crypto.subtle.verify(
      { name: 'ECDSA', hash: 'SHA-256' },
      await serverKey(server),
      decode(signature),
      utf8(`${head}.${claims}`),
    )
  } catch {
    return false
  }
}
