import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { decode, encode, parse, utf8 } from '../src/bytes.js'
import relay, { network } from '../src/index.js'
import { limiter, phones, synaServer } from './fakes.js'

const APPLE = 'ab'.repeat(32)
const GOOGLE = 'fcm-token:APA91b_'.padEnd(140, 'x')
const PACKET = crypto.getRandomValues(new Uint8Array(500))

let world
let server
let log

beforeEach(async () => {
  world = await phones()
  server = await synaServer(world.env.ORIGIN)
  log = mock.method(console, 'error', () => {})
})
afterEach(() => {
  world.close()
  mock.restoreAll()
})

const send = (path, init) => relay.fetch(new Request(`${world.env.ORIGIN}${path}`, init), world.env)

async function register(device = {}) {
  return send('/v1/addresses', {
    method: 'POST',
    headers: { 'cf-connecting-ip': '192.0.2.1' },
    body: JSON.stringify({ platform: 'apns', token: APPLE, server: server.key, ...device }),
  })
}

async function addressOf(device) {
  const response = await register(device)
  assert.equal(response.status, 201)
  const { endpoint } = await response.json()
  assert.ok(endpoint.startsWith(`${world.env.ORIGIN}/v1/`))
  return new URL(endpoint).pathname
}

async function push(path, { authorization, body = PACKET, ...headers } = {}) {
  const response = await send(path, {
    method: 'POST',
    headers: {
      authorization: authorization ?? (await server.sign()),
      'content-encoding': 'aes128gcm',
      ttl: '86400',
      topic: 'mark-of-a-place',
      ...headers,
    },
    body,
  })
  return response.status
}

test('a packet reaches Apple as it came, with words for a phone that cannot open it', async () => {
  assert.equal(await push(await addressOf()), 201)
  const [asked] = world.seen
  assert.equal(asked.url, `/3/device/${APPLE}`)
  assert.equal(asked.headers['apns-topic'], 'com.usesyna.app')
  assert.equal(asked.headers['apns-push-type'], 'alert')
  assert.equal(asked.headers['apns-collapse-id'], 'mark-of-a-place')
  assert.ok(Math.abs(asked.headers['apns-expiration'] - Date.now() / 1000 - 86400) < 5)
  assert.deepEqual(decode(asked.body.packet), PACKET)
  assert.deepEqual(asked.body.aps, {
    alert: { 'loc-key': 'PUSH_UNREADABLE' },
    sound: 'default',
    'mutable-content': 1,
    'content-available': 1,
  })
  const [head, claims, signature] = asked.headers.authorization.replace('bearer ', '').split('.')
  assert.equal(parse(head).kid, 'KEY')
  assert.equal(parse(claims).iss, 'TEAM')
  const algorithm = { name: 'ECDSA', hash: 'SHA-256' }
  const text = utf8(`${head}.${claims}`)
  assert.ok(await crypto.subtle.verify(algorithm, world.apns.publicKey, decode(signature), text))
})

test('a packet reaches Google as data only', async () => {
  assert.equal(await push(await addressOf({ platform: 'fcm', token: GOOGLE })), 201)
  const [token, asked] = world.seen
  const [head, claims, signature] = token.assertion.split('.')
  assert.equal(parse(claims).scope, 'https://www.googleapis.com/auth/firebase.messaging')
  const text = utf8(`${head}.${claims}`)
  const good = crypto.subtle.verify(
    'RSASSA-PKCS1-v1_5',
    world.google.publicKey,
    decode(signature),
    text,
  )
  assert.ok(await good)
  assert.equal(asked.url, '/v1/projects/syna-test/messages:send')
  assert.equal(asked.headers.authorization, 'Bearer google-access')
  assert.deepEqual(asked.body, {
    message: {
      token: GOOGLE,
      data: { packet: encode(PACKET) },
      android: { priority: 'HIGH', ttl: '86400s' },
    },
  })
})

test('an address says nothing of the device and is never the same', async () => {
  const [one, two] = [await addressOf(), await addressOf()]
  assert.notEqual(one, two)
  const bytes = Buffer.from(decode(one.split('/').at(-1))).toString('latin1')
  assert.ok(!bytes.includes(APPLE) && !bytes.includes(server.key))
})

test('an address that was changed, or of another relay, is gone', async () => {
  const path = await addressOf()
  const last = path.at(-2) === 'A' ? 'B' : 'A'
  assert.equal(await push(`${path.slice(0, -2)}${last}${path.at(-1)}`), 410)
  assert.equal(await push('/v1/abc'), 410)
  world.env.SEAL_KEY = encode(crypto.getRandomValues(new Uint8Array(32)))
  assert.equal(await push(path), 410)
  assert.equal(world.seen.length, 0)
})

test('only the server the address was made for may use it', async () => {
  const path = await addressOf()
  const other = await synaServer(world.env.ORIGIN)
  const refused = {
    'another server': await other.sign(),
    'another server that shows the key of this one': await other.sign({ k: server.key }),
    'a signature for another push service': await server.sign({
      aud: 'https://fcm.googleapis.com',
    }),
    'an old signature': await server.sign({ life: -10 }),
    'a signature that lasts too long': await server.sign({ life: 3 * 24 * 3600 }),
    'no signature': '',
    'half of one': 'vapid t=a.b, k=c',
  }
  for (const [name, authorization] of Object.entries(refused)) {
    assert.equal(await push(path, { authorization }), 403, name)
  }
  assert.equal(world.seen.length, 0)
  // None of them used up what the server may send.
  assert.equal(world.env.SERVER_LIMIT.keys.size, 0)
})

test('what is too large or not a push message is refused', async () => {
  const path = await addressOf()
  assert.equal(await push(path, { body: new Uint8Array(2801) }), 413)
  const { readable, writable } = new TransformStream()
  void new Blob([new Uint8Array(5000)])
    .stream()
    .pipeTo(writable)
    .catch(() => {})
  const streamed = await send(path, {
    method: 'POST',
    duplex: 'half',
    headers: { authorization: await server.sign(), 'content-encoding': 'aes128gcm', ttl: '0' },
    body: readable,
  })
  assert.equal(streamed.status, 413)
  world.env.DEVICE_LIMIT.keys.clear()
  assert.equal(await push(path, { body: new Uint8Array(0) }), 400)
  assert.equal(await push(path, { ttl: 'soon' }), 400)
  assert.equal(await push(path, { 'content-encoding': 'aesgcm' }), 415)
  assert.equal(world.seen.length, 0)
  assert.equal((await send(path)).status, 405)
  assert.equal((await send('/')).status, 404)
})

test('the largest packet fits in what Apple and Google take', async () => {
  const body = new Uint8Array(2800)
  assert.equal(await push(await addressOf(), { body }), 201)
  assert.equal(await push(await addressOf({ platform: 'fcm', token: GOOGLE }), { body }), 201)
  assert.ok(world.seen[0].size <= 4096)
  assert.ok('packet'.length + world.seen.at(-1).body.message.data.packet.length <= 4096)
})

test('a device and a server have limits of their own', async () => {
  const path = await addressOf()
  const statuses = []
  for (let i = 0; i < 4; i += 1) statuses.push(await push(path))
  assert.deepEqual(statuses, [201, 201, 201, 429])
  // The count is of the device: another address of it does not start again.
  assert.equal(await push(await addressOf()), 429)
  // What one server used up is not of another that writes to the same phone.
  const second = await synaServer(world.env.ORIGIN)
  const same = await addressOf({ server: second.key })
  assert.equal(await push(same, { authorization: await second.sign() }), 201)
  assert.equal(await push(await addressOf({ token: 'cd'.repeat(32) })), 429)
  const other = await synaServer(world.env.ORIGIN)
  const device = await addressOf({ token: 'cd'.repeat(32), server: other.key })
  assert.equal(await push(device, { authorization: await other.sign() }), 201)
  const keys = [...world.env.SERVER_LIMIT.keys.keys(), ...world.env.DEVICE_LIMIT.keys.keys()]
  assert.ok(!keys.includes(server.key) && !keys.includes(APPLE))
})

test('addresses are not made without end nor for anything', async () => {
  const wrong = [
    { token: 'not hex' },
    { platform: 'windows' },
    { platform: 'constructor' },
    { server: 'abc' },
    { server: undefined },
    { token: { a: 1 } },
    { token: '../../x'.padEnd(64, '/') },
  ]
  for (const device of wrong) assert.equal((await register(device)).status, 400)
  assert.equal((await register({ more: 'x'.repeat(3000) })).status, 413)
  assert.equal((await send('/v1/addresses', { method: 'POST', body: 'null' })).status, 400)
  world.env.ADDRESS_LIMIT = { limit: async () => ({ success: false }) }
  assert.equal((await register()).status, 429)
})

test('a dead device is told as gone and trouble of ours is not', async () => {
  world.env.DEVICE_LIMIT = world.env.SERVER_LIMIT = { limit: async () => ({ success: true }) }
  const apple = await addressOf()
  const google = await addressOf({ platform: 'fcm', token: GOOGLE })
  const cases = [
    [apple, 410, { reason: 'Unregistered' }, 410],
    [apple, 400, { reason: 'BadDeviceToken' }, 410],
    [apple, 429, { reason: 'TooManyRequests' }, 429],
    [apple, 429, { reason: 'TooManyProviderTokenUpdates' }, 502],
    [apple, 403, { reason: 'InvalidProviderToken' }, 502],
    [apple, 503, { reason: 'Shutdown' }, 502],
    [google, 404, { error: { details: [{ errorCode: 'UNREGISTERED' }] } }, 410],
    [google, 403, { error: { details: [{ errorCode: 'SENDER_ID_MISMATCH' }] } }, 410],
    [google, 400, { error: { details: [{ fieldViolations: [{ field: 'message.token' }] }] } }, 410],
    [google, 400, { error: { details: [{ errorCode: 'INVALID_ARGUMENT' }] } }, 502],
    [google, 404, { error: { message: 'no such project' } }, 502],
    [google, 500, {}, 502],
  ]
  for (const [path, status, body, expected] of cases) {
    world.answer(status, body)
    assert.equal(await push(path), expected, JSON.stringify(body))
  }
  const written = log.mock.calls.flatMap((call) => call.arguments).join('\n')
  assert.match(written, /apns 403 InvalidProviderToken/)
  for (const secret of [apple, google, APPLE, GOOGLE, server.key]) {
    assert.ok(!written.includes(secret.replace('/v1/', '')))
  }
})

test('a call that fails is told without its address', async () => {
  const path = await addressOf()
  world.env.APNS_URL = 'http://127.0.0.1:1'
  assert.equal(await push(path), 502)
  assert.deepEqual(
    log.mock.calls.map((call) => call.arguments),
    [['failed: TypeError']],
  )
})

test('a sandbox device goes to the sandbox of Apple', async () => {
  delete world.env.APNS_URL
  const asked = mock.method(globalThis, 'fetch', async () => new Response())
  await push(await addressOf({ platform: 'apns-sandbox' }))
  await push(await addressOf())
  assert.deepEqual(
    asked.mock.calls.map((call) => new URL(call.arguments[0]).host),
    ['api.sandbox.push.apple.com', 'api.push.apple.com'],
  )
})

test('an address nobody renewed ends', async () => {
  const path = await addressOf()
  mock.timers.enable({ apis: ['Date'], now: Date.now() + 59 * 24 * 3600 * 1000 })
  assert.equal(await push(path), 201)
  mock.timers.tick(2 * 24 * 3600 * 1000)
  assert.equal(await push(path), 410)
  assert.equal(await push(await addressOf()), 201)
  mock.timers.reset()
})

test('an IPv6 network counts as one', () => {
  const of = (ip) => network(new Request('https://x', { headers: { 'cf-connecting-ip': ip } }))
  const same = ['2001:db8:0:7::1', '2001:db8::7:a:b:c:d', '2001:0DB8:0000:0007:ffff::']
  assert.deepEqual([...new Set(same.map(of))], ['2001:db8:0:7::/64'])
  assert.notEqual(of('2001:db8:0:8::1'), of(same[0]))
  assert.equal(of('::1'), '0:0:0:0::/64')
  assert.equal(of('192.0.2.1'), '192.0.2.1')
})

test('who only fails is no longer listened to, and the others are', async () => {
  world.env.FAILURE_LIMIT = limiter(3)
  const from = { 'cf-connecting-ip': '2001:db8:1:1::1' }
  const path = await addressOf()
  const statuses = []
  for (let i = 0; i < 5; i += 1) statuses.push(await push('/v1/abc', from))
  assert.deepEqual(statuses, [410, 410, 410, 410, 429])
  assert.equal(await push(path, { 'cf-connecting-ip': '2001:db8:1:1::2' }), 429)
  assert.equal(await push(path, { 'cf-connecting-ip': '2001:db8:1:2::1' }), 201)
  mock.timers.enable({ apis: ['Date'], now: Date.now() + 61_000 })
  assert.equal(await push(path, from), 201)
  mock.timers.reset()
})

test('all together have a top', async () => {
  const path = await addressOf()
  world.env.TOTAL_LIMIT = limiter(1)
  assert.equal(await push(path), 201)
  assert.equal(await push(path), 429)
  assert.equal((await register()).status, 201)
  assert.equal((await register()).status, 429)
})
