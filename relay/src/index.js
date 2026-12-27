/*
 * The push service of the Syna app (RFC 8030), between the Syna servers and Apple or Google,
 * which take notifications only from who holds the keys of the app.
 *
 *   POST /v1/addresses   the app: `{ platform, token, server }` gives `{ endpoint }`,
 *                        an address for this device that only the server with that key may use.
 *   POST /v1/<address>   a server: a message encrypted for the device (RFC 8291), signed with
 *                        that key (RFC 8292).
 *
 * The messages are opened on the phone, with keys that never come here. Nothing is stored: the
 * device is in the address, sealed (address.js). The log gets only what went wrong with Apple or
 * Google: no address, no device, no server.
 *
 * Settings of the Worker (wrangler.toml), and its secrets (`npx wrangler@4 secret put NAME`):
 *
 *   SEAL_KEY       32 random bytes in base64url:
 *                  openssl rand -base64 32 | tr '+/' '-_' | tr -d '='
 *                  With another key every address stops working, and notifications stay off on
 *                  every device until its person turns them on again.
 *   APNS_KEY       the content of the .p8 file of the APNs key; APNS_KEY_ID and APNS_TEAM_ID
 *                  are the names of the key and of the team.
 *   FCM_ACCOUNT    the JSON of a Google service account that may only send messages.
 */
import { open, seal } from './address.js'
import { sendToApple } from './apple.js'
import { encode, utf8 } from './bytes.js'
import { sendToGoogle } from './google.js'
import { serverKey, signedBy } from './vapid.js'

// Apple and Google take 4096 bytes, with the packet in base64 and a few words around it.
const LARGEST_PACKET = 2800
const LARGEST_REQUEST = 2048
const LONGEST_TTL = 28 * 24 * 3600

// `apns-sandbox`: an app installed from Xcode, which Apple reaches at another address.
const APPLE = /^[0-9a-f]{64,200}$/
const TOKENS = { apns: APPLE, 'apns-sandbox': APPLE, fcm: /^[\w:.-]{20,1000}$/ }

const answer = (status, headers) => new Response(null, { status, headers })

/** The body of a request, or null when it is larger than `most`. */
async function read(request, most) {
  if (Number(request.headers.get('content-length')) > most) return null
  const parts = []
  let size = 0
  for await (const part of request.body ?? []) {
    size += part.length
    if (size > most) return null
    parts.push(part)
  }
  return new Uint8Array(await new Blob(parts).arrayBuffer())
}

async function within(limit, key) {
  return (await limit.limit({ key })).success
}

/** A name for the counts that says nothing of who it is. */
async function mark(text) {
  return encode(await crypto.subtle.digest('SHA-256', utf8(text)))
}

async function makeAddress(request, env) {
  if (!(await within(env.ADDRESS_LIMIT, request.headers.get('cf-connecting-ip') ?? ''))) {
    return answer(429, { 'retry-after': '60' })
  }
  const body = await read(request, LARGEST_REQUEST)
  if (!body) return answer(413)
  let asked
  try {
    asked = JSON.parse(new TextDecoder().decode(body)) ?? {}
  } catch {
    return answer(400)
  }
  const { platform, token, server } = asked
  const known = Object.hasOwn(TOKENS, platform) && typeof token === 'string'
  if (!known || !TOKENS[platform].test(token) || !(await serverKey(server))) return answer(400)
  const address = await seal(env, { platform, token, server })
  return Response.json({ endpoint: `${env.ORIGIN}/v1/${address}` }, { status: 201 })
}

async function push(request, env, address) {
  const device = await open(env, address)
  if (!device) return answer(404)
  if (!(await signedBy(request.headers.get('authorization'), device.server, env.ORIGIN))) {
    return answer(403)
  }
  if (request.headers.get('content-encoding') !== 'aes128gcm') return answer(415)
  const ttl = Number(request.headers.get('ttl') ?? NaN)
  const topic = request.headers.get('topic')
  if (!Number.isInteger(ttl) || ttl < 0 || (topic && !/^[\w-]{1,32}$/.test(topic)))
    return answer(400)
  // Counted once the signature is good: nobody uses up the limit of another.
  const allowed =
    (await within(env.SERVER_LIMIT, await mark(device.server))) &&
    (await within(env.DEVICE_LIMIT, await mark(device.token)))
  if (!allowed) return answer(429, { 'retry-after': '60' })
  const packet = await read(request, LARGEST_PACKET)
  if (!packet) return answer(413)
  if (!packet.length) return answer(400)
  const send = device.platform === 'fcm' ? sendToGoogle : sendToApple
  const { status, reason } = await send(env, device, encode(packet), {
    ttl: Math.min(ttl, LONGEST_TTL),
    topic,
  })
  if (reason) console.error(reason)
  return answer(status)
}

export default {
  async fetch(request, env) {
    const [, address] = /^\/v1\/([\w-]+)$/.exec(new URL(request.url).pathname) ?? []
    if (!address) return answer(404)
    if (request.method !== 'POST') return answer(405, { allow: 'POST' })
    try {
      return await (address === 'addresses'
        ? makeAddress(request, env)
        : push(request, env, address))
    } catch (error) {
      // An error may quote the address it was calling, which names a device.
      console.error(`failed: ${error instanceof Error ? error.name : 'unknown'}`)
      return answer(502)
    }
  },
}
