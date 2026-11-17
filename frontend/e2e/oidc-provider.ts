/**
 * A minimal OpenID Connect provider for the end-to-end suite: discovery document, signing
 * keys, an authorize endpoint that sends the browser straight back with a code, and a token
 * endpoint that issues a signed ID token. It signs in whoever the test last asked for:
 *
 *   POST /_control  {"email": "sam@example.com", "name": "Sam", "emailVerified": true}
 *   POST /_control  {"deny": true}   the next sign-in is refused at the provider
 *
 *   node --experimental-strip-types e2e/oidc-provider.ts   (port SYNA_E2E_OIDC_PORT)
 */
import { createSign, generateKeyPairSync, randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import type { IncomingMessage, ServerResponse } from 'node:http'

const PORT = Number(process.env.SYNA_E2E_OIDC_PORT ?? 9020)
const ISSUER = `http://127.0.0.1:${PORT}`
const KEY_ID = 'e2e-key'

const { publicKey, privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048 })
const jwk = { ...publicKey.export({ format: 'jwk' }), kid: KEY_ID, use: 'sig', alg: 'RS256' }

let identity = { email: 'sam@example.com', name: 'Sam Single', emailVerified: true, deny: false }
const codes = new Map<string, { nonce: string; email: string; name: string; verified: boolean }>()

const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString('base64url')

function signToken(claims: Record<string, unknown>): string {
  const body = `${encode({ alg: 'RS256', typ: 'JWT', kid: KEY_ID })}.${encode(claims)}`
  return `${body}.${createSign('RSA-SHA256').update(body).sign(privateKey).toString('base64url')}`
}

async function readBody(request: IncomingMessage): Promise<string> {
  const chunks: Buffer[] = []
  for await (const chunk of request) chunks.push(chunk as Buffer)
  return Buffer.concat(chunks).toString('utf8')
}

function send(response: ServerResponse, status: number, body: unknown, headers = {}) {
  response.writeHead(status, { 'content-type': 'application/json', ...headers })
  response.end(JSON.stringify(body))
}

createServer(async (request, response) => {
  const url = new URL(request.url ?? '/', ISSUER)
  if (url.pathname === '/.well-known/openid-configuration') {
    return send(response, 200, {
      issuer: ISSUER,
      authorization_endpoint: `${ISSUER}/authorize`,
      token_endpoint: `${ISSUER}/token`,
      jwks_uri: `${ISSUER}/jwks`,
      id_token_signing_alg_values_supported: ['RS256'],
      token_endpoint_auth_methods_supported: ['client_secret_basic', 'client_secret_post'],
    })
  }
  if (url.pathname === '/jwks') return send(response, 200, { keys: [jwk] })
  if (url.pathname === '/_control' && request.method === 'POST') {
    identity = { ...identity, deny: false, ...(JSON.parse(await readBody(request)) as object) }
    return send(response, 200, identity)
  }
  if (url.pathname === '/authorize') {
    const redirect = new URL(url.searchParams.get('redirect_uri') ?? '')
    redirect.searchParams.set('state', url.searchParams.get('state') ?? '')
    if (identity.deny) {
      redirect.searchParams.set('error', 'access_denied')
    } else {
      const code = randomUUID()
      codes.set(code, {
        nonce: url.searchParams.get('nonce') ?? '',
        email: identity.email,
        name: identity.name,
        verified: identity.emailVerified,
      })
      redirect.searchParams.set('code', code)
    }
    response.writeHead(302, { location: redirect.toString() })
    return response.end()
  }
  if (url.pathname === '/token' && request.method === 'POST') {
    const form = new URLSearchParams(await readBody(request))
    const grant = codes.get(form.get('code') ?? '')
    if (!grant) return send(response, 400, { error: 'invalid_grant' })
    codes.delete(form.get('code') ?? '')
    const authorization = request.headers.authorization ?? ''
    const clientId = authorization.startsWith('Basic ')
      ? Buffer.from(authorization.slice(6), 'base64').toString().split(':')[0]
      : form.get('client_id')
    const now = Math.floor(Date.now() / 1000)
    return send(response, 200, {
      access_token: randomUUID(),
      token_type: 'Bearer',
      id_token: signToken({
        iss: ISSUER,
        sub: `sub-${grant.email}`,
        aud: clientId,
        iat: now,
        exp: now + 300,
        nonce: grant.nonce,
        email: grant.email,
        email_verified: grant.verified,
        name: grant.name,
      }),
    })
  }
  send(response, 404, { error: 'not_found' })
}).listen(PORT, '127.0.0.1')
