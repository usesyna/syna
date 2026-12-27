import { encode, json, utf8 } from './bytes.js'

// Apple refuses a token older than an hour, and one renewed more than once in 20 minutes.
const TOKEN_LIFE = 40 * 60
let provider = { until: 0 }

function pem(text) {
  const body = text.replace(/-----[^-]+-----|\s|\\n/g, '')
  return Uint8Array.from(atob(body), (c) => c.charCodeAt(0))
}

async function token(env) {
  const now = Math.floor(Date.now() / 1000)
  if (provider.until > now && provider.id === env.APNS_KEY_ID) return provider.token
  const key = await crypto.subtle.importKey(
    'pkcs8',
    pem(env.APNS_KEY),
    { name: 'ECDSA', namedCurve: 'P-256' },
    false,
    ['sign'],
  )
  const text = `${json({ alg: 'ES256', kid: env.APNS_KEY_ID })}.${json({ iss: env.APNS_TEAM_ID, iat: now })}`
  const signature = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, key, utf8(text))
  provider = { id: env.APNS_KEY_ID, until: now + TOKEN_LIFE, token: `${text}.${encode(signature)}` }
  return provider.token
}

/** What the phone shows when it cannot open the packet: words of the app, in its language. */
const UNREADABLE = {
  alert: { 'loc-key': 'PUSH_UNREADABLE' },
  sound: 'default',
  'mutable-content': 1,
  // Wakes the app too, for a moment: what its widgets show is updated.
  'content-available': 1,
}

/** Hands a packet to Apple. Answers with a status for the server and, for the log, a reason. */
export async function sendToApple(env, device, packet, { ttl, topic }) {
  const host =
    device.platform === 'apns-sandbox'
      ? 'https://api.sandbox.push.apple.com'
      : 'https://api.push.apple.com'
  const response = await fetch(`${env.APNS_URL ?? host}/3/device/${device.token}`, {
    method: 'POST',
    headers: {
      authorization: `bearer ${await token(env)}`,
      'apns-topic': env.APNS_TOPIC,
      'apns-push-type': 'alert',
      'apns-priority': '10',
      'apns-expiration': String(ttl ? Math.floor(Date.now() / 1000) + ttl : 0),
      // A newer notification of the same place replaces the one before.
      ...(topic ? { 'apns-collapse-id': topic } : {}),
    },
    body: JSON.stringify({ aps: UNREADABLE, packet }),
  })
  if (response.ok) {
    await response.body?.cancel()
    return { status: 201 }
  }
  const { reason } = await response.json().catch(() => ({}))
  const gone = ['BadDeviceToken', 'DeviceTokenNotForTopic', 'Unregistered', 'ExpiredToken']
  if (response.status === 410 || gone.includes(reason)) return { status: 410 }
  if (reason === 'PayloadTooLarge') return { status: 413 }
  // Too many for this device, which is not the same as too many of our own tokens.
  if (reason === 'TooManyRequests') return { status: 429 }
  return { status: 502, reason: `apns ${response.status} ${reason ?? ''}` }
}
