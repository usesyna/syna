import { encode, json, utf8 } from './bytes.js'

const SCOPE = 'https://www.googleapis.com/auth/firebase.messaging'
let access = { until: 0 }

/** `FCM_ACCOUNT`: the JSON file of a service account that may only send messages. */
async function token(env, account) {
  const now = Math.floor(Date.now() / 1000)
  if (access.until > now && access.email === account.client_email) return access.token
  const der = atob(account.private_key.replace(/-----[^-]+-----|\s/g, ''))
  const key = await crypto.subtle.importKey(
    'pkcs8',
    Uint8Array.from(der, (c) => c.charCodeAt(0)),
    { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' },
    false,
    ['sign'],
  )
  const audience = 'https://oauth2.googleapis.com/token'
  const claims = {
    iss: account.client_email,
    scope: SCOPE,
    aud: audience,
    iat: now,
    exp: now + 3600,
  }
  const text = `${json({ alg: 'RS256', typ: 'JWT' })}.${json(claims)}`
  const signature = await crypto.subtle.sign('RSASSA-PKCS1-v1_5', key, utf8(text))
  const response = await fetch(env.FCM_URL ? `${env.FCM_URL}/token` : audience, {
    method: 'POST',
    body: new URLSearchParams({
      grant_type: 'urn:ietf:params:oauth:grant-type:jwt-bearer',
      assertion: `${text}.${encode(signature)}`,
    }),
  })
  if (!response.ok) throw new Error(`google token ${response.status}`)
  const { access_token, expires_in } = await response.json()
  access = { email: account.client_email, token: access_token, until: now + expires_in - 300 }
  return access.token
}

/** Hands a packet to Google. Answers with a status for the server and, for the log, a reason. */
export async function sendToGoogle(env, device, packet, { ttl }) {
  const account = JSON.parse(env.FCM_ACCOUNT)
  const host = env.FCM_URL ?? 'https://fcm.googleapis.com'
  const response = await fetch(`${host}/v1/projects/${account.project_id}/messages:send`, {
    method: 'POST',
    headers: {
      authorization: `Bearer ${await token(env, account)}`,
      'content-type': 'application/json',
    },
    // Data only: the app shows it, and Google has no text to show. No `collapse_key`: a device
    // takes four at most, and the app itself replaces what is about the same place.
    body: JSON.stringify({
      message: {
        token: device.token,
        data: { packet },
        android: { priority: 'HIGH', ttl: `${ttl}s` },
      },
    }),
  })
  if (response.ok) {
    await response.body?.cancel()
    return { status: 201 }
  }
  const { error } = await response.json().catch(() => ({}))
  const details = error?.details ?? []
  const code = details.find((detail) => detail.errorCode)?.errorCode
  const wrongToken = details.some((detail) =>
    detail.fieldViolations?.some((violation) => violation.field === 'message.token'),
  )
  if (['UNREGISTERED', 'SENDER_ID_MISMATCH'].includes(code) || wrongToken) return { status: 410 }
  if (response.status === 429) return { status: 429 }
  return { status: 502, reason: `fcm ${response.status} ${code ?? ''}` }
}
