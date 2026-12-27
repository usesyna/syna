import { afterEach, describe, expect, it, vi } from 'vitest'
import { lookHere, pushState, turnOnPush } from './push'
import type { PushFacts } from './push'

const base: PushFacts = {
  browserCanPush: true,
  serverCanPush: true,
  permission: 'granted',
  browserSubscribed: true,
  serverKnows: true,
}

describe('pushState', () => {
  it('is on only when the browser and the server both have the device', () => {
    expect(pushState(base)).toBe('on')
    expect(pushState({ ...base, serverKnows: false })).toBe('off')
    expect(pushState({ ...base, browserSubscribed: false })).toBe('off')
  })

  it('says why it cannot work, most basic reason first', () => {
    expect(pushState({ ...base, browserCanPush: false, serverCanPush: false })).toBe('unsupported')
    expect(pushState({ ...base, serverCanPush: false })).toBe('unavailable')
    expect(pushState({ ...base, permission: 'denied' })).toBe('blocked')
  })

  it('asks nothing of a person who has not decided yet', () => {
    expect(pushState({ ...base, permission: 'default', browserSubscribed: false })).toBe('off')
  })
})

describe('a browser subscribed with the key the server had before', () => {
  const bytes = (key: string) => Uint8Array.from(atob(key), (c) => c.charCodeAt(0)).buffer
  const subscribed = (key: string) => ({
    options: { applicationServerKey: bytes(key) },
    unsubscribe: vi.fn(() => Promise.resolve(true)),
    toJSON: () => ({
      endpoint: `https://push.example.com/${key}`,
      keys: { p256dh: 'p', auth: 'a' },
    }),
  })
  const before = subscribed('b2xk')
  const after = subscribed('bmV3')
  const manager = { getSubscription: vi.fn(), subscribe: vi.fn(() => Promise.resolve(after)) }
  const registration = { pushManager: manager }

  function browser(has: object) {
    manager.getSubscription.mockResolvedValue(has)
    vi.stubGlobal('PushManager', class {})
    vi.stubGlobal('Notification', {
      permission: 'granted',
      requestPermission: () => Promise.resolve('granted'),
    })
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: {
        getRegistration: () => Promise.resolve(registration),
        register: () => Promise.resolve(registration),
        ready: Promise.resolve(registration),
      },
    })
    const fetched = vi.fn<(request: Request) => Promise<Response>>(() =>
      Promise.resolve(Response.json({ id: 'd1' }, { status: 201 })),
    )
    vi.stubGlobal('fetch', fetched)
    return fetched
  }
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
    Reflect.deleteProperty(navigator, 'serviceWorker')
    localStorage.clear()
  })

  it('is off, and subscribes again when turned on', async () => {
    const source = { key: 'bmV3', relay: '' }
    const fetched = browser(before)
    expect((await lookHere('u', source)).browserSubscribed).toBe(false)
    await turnOnPush(source, 'u')
    expect(before.unsubscribe).toHaveBeenCalledOnce()
    expect(manager.subscribe).toHaveBeenCalledOnce()
    const sent = (await fetched.mock.calls[0]![0].json()) as { endpoint: string }
    expect(sent.endpoint).toBe('https://push.example.com/bmV3')
  })

  it('takes the place of the device it was, while the server has it', async () => {
    const source = { key: 'bmV3', relay: '' }
    for (const [listed, replaces] of [
      ['d0', 'd0'],
      ['another', undefined],
    ]) {
      const fetched = browser(before)
      fetched.mockImplementation((request) =>
        Promise.resolve(
          request.method === 'GET'
            ? Response.json([{ id: listed }])
            : Response.json({ id: 'd1' }, { status: 201 }),
        ),
      )
      localStorage.setItem('syna.push.device', JSON.stringify({ u: 'd0' }))
      await turnOnPush(source, 'u')
      const sent = (await fetched.mock.calls.at(-1)![0].json()) as { replaces?: string }
      expect(sent.replaces).toBe(replaces)
    }
  })

  it('stays as it is with the same key', async () => {
    const source = { key: 'bmV3', relay: '' }
    browser(after)
    expect((await lookHere('u', source)).browserSubscribed).toBe(true)
    await turnOnPush(source, 'u')
    expect(after.unsubscribe).not.toHaveBeenCalled()
    expect(manager.subscribe).not.toHaveBeenCalled()
  })
})
