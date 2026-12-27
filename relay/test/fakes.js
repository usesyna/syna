import { createServer } from 'node:http'
import { encode, json, utf8 } from '../src/bytes.js'

const EC = { name: 'ECDSA', namedCurve: 'P-256' }
const ES256 = { name: 'ECDSA', hash: 'SHA-256' }
const RS256 = {
  name: 'RSASSA-PKCS1-v1_5',
  hash: 'SHA-256',
  modulusLength: 2048,
  publicExponent: new Uint8Array([1, 0, 1]),
}

async function pem(key) {
  const der = await crypto.subtle.exportKey('pkcs8', key)
  return `-----BEGIN PRIVATE KEY-----\n${Buffer.from(der).toString('base64')}\n-----END PRIVATE KEY-----\n`
}

/** A Syna server: its key and what it signs with it. */
export async function synaServer(origin) {
  const pair = await crypto.subtle.generateKey(EC, true, ['sign', 'verify'])
  const key = encode(await crypto.subtle.exportKey('raw', pair.publicKey))
  return {
    key,
    async sign({ aud = origin, life = 3600, k = key } = {}) {
      const exp = Math.floor(Date.now() / 1000) + life
      const text = `${json({ typ: 'JWT', alg: 'ES256' })}.${json({ aud, exp, sub: 'https://syna.example.com' })}`
      const signature = await crypto.subtle.sign(ES256, pair.privateKey, utf8(text))
      return `vapid t=${text}.${encode(signature)}, k=${k}`
    },
  }
}

/** A limit as the binding of Cloudflare counts it. */
export function limiter(most) {
  const counts = new Map()
  return {
    keys: counts,
    async limit({ key }) {
      const count = (counts.get(key) ?? 0) + 1
      counts.set(key, count)
      return { success: count <= most }
    },
  }
}

/** Apple and Google in one: what they were asked, and what they answer next. */
export async function phones() {
  const apns = await crypto.subtle.generateKey(EC, true, ['sign', 'verify'])
  const google = await crypto.subtle.generateKey(RS256, true, ['sign', 'verify'])
  const seen = []
  const next = { status: 200, body: {} }
  const http = createServer(async (request, response) => {
    let text = ''
    for await (const part of request) text += part
    const { url, headers } = request
    if (url === '/token') {
      seen.push({ url, assertion: new URLSearchParams(text).get('assertion') })
      response.end(JSON.stringify({ access_token: 'google-access', expires_in: 3600 }))
      return
    }
    seen.push({ url, headers, size: text.length, body: JSON.parse(text) })
    response.writeHead(next.status, { 'content-type': 'application/json' })
    response.end(JSON.stringify(next.body))
  })
  await new Promise((ready) => http.listen(0, '127.0.0.1', ready))
  const url = `http://127.0.0.1:${http.address().port}`
  return {
    apns,
    google,
    seen,
    answer: (status, body = {}) => Object.assign(next, { status, body }),
    close: () => http.close(),
    env: {
      ORIGIN: 'https://push.example.com',
      SEAL_KEY: encode(crypto.getRandomValues(new Uint8Array(32))),
      APNS_URL: url,
      APNS_TOPIC: 'com.usesyna.app',
      APNS_TEAM_ID: 'TEAM',
      APNS_KEY_ID: 'KEY',
      APNS_KEY: await pem(apns.privateKey),
      FCM_URL: url,
      FCM_ACCOUNT: JSON.stringify({
        project_id: 'syna-test',
        client_email: 'relay@syna-test.example.com',
        private_key: await pem(google.privateKey),
      }),
      SERVER_LIMIT: limiter(5),
      DEVICE_LIMIT: limiter(3),
      ADDRESS_LIMIT: limiter(100),
      FAILURE_LIMIT: limiter(100),
      TOTAL_LIMIT: limiter(1000),
    },
  }
}
