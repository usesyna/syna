import { describe, expect, it } from 'vitest'
import {
  creationOptions,
  deviceLabel,
  fromBase64Url,
  passkeyFailure,
  requestOptions,
  toBase64Url,
} from './webauthn'

describe('base64url', () => {
  it('writes bytes without padding and with the url alphabet', () => {
    expect(toBase64Url(new Uint8Array([251, 255, 254]))).toBe('-__-')
    expect(toBase64Url(new Uint8Array([1]))).toBe('AQ')
    expect(toBase64Url(new Uint8Array([1, 2]).buffer)).toBe('AQI')
    expect(toBase64Url(new Uint8Array())).toBe('')
  })

  it('reads back what it wrote, whatever the length', () => {
    for (let length = 0; length < 70; length += 1) {
      const bytes = Uint8Array.from({ length }, (_, index) => (index * 37 + length) % 256)
      expect([...fromBase64Url(toBase64Url(bytes))]).toEqual([...bytes])
    }
  })
})

describe('options', () => {
  it('turns the byte values of registration options into buffers and keeps the rest', () => {
    const options = creationOptions({
      rp: { id: 'localhost', name: 'Syna' },
      user: { id: 'AQID', name: 'mia@example.com', displayName: 'Mia Rossi' },
      challenge: '_w',
      pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
      timeout: 300000,
      attestation: 'none',
      authenticatorSelection: { residentKey: 'required', userVerification: 'required' },
      excludeCredentials: [{ id: 'BAU', type: 'public-key', transports: ['internal'] }],
    })

    expect([...new Uint8Array(options.challenge as ArrayBuffer)]).toEqual([255])
    expect([...new Uint8Array(options.user.id as ArrayBuffer)]).toEqual([1, 2, 3])
    expect(options.user.name).toBe('mia@example.com')
    expect(options.authenticatorSelection).toEqual({
      residentKey: 'required',
      userVerification: 'required',
    })
    const [excluded] = options.excludeCredentials ?? []
    expect([...new Uint8Array(excluded?.id as ArrayBuffer)]).toEqual([4, 5])
    expect(excluded?.transports).toEqual(['internal'])
  })

  it('asks for any passkey of the site when signing in', () => {
    const options = requestOptions({
      rpId: 'localhost',
      challenge: 'AQ',
      allowCredentials: [],
      userVerification: 'required',
    })

    expect(options.allowCredentials).toEqual([])
    expect(options.userVerification).toBe('required')
    expect(options.rpId).toBe('localhost')
  })
})

describe('passkeyFailure', () => {
  it('tells a dismissed dialog from a passkey that is already there', () => {
    expect(passkeyFailure(new DOMException('x', 'NotAllowedError'))).toBe('cancelled')
    expect(passkeyFailure(new DOMException('x', 'AbortError'))).toBe('cancelled')
    expect(passkeyFailure(new DOMException('x', 'InvalidStateError'))).toBe('alreadyAdded')
    expect(passkeyFailure(new DOMException('x', 'SecurityError'))).toBe('unavailable')
  })

  it('leaves the errors of the API alone', () => {
    expect(passkeyFailure(new Error('refused'))).toBeNull()
    expect(passkeyFailure(undefined)).toBeNull()
  })
})

describe('deviceLabel', () => {
  it('names where a passkey was made', () => {
    const mac =
      'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/141.0 Safari/537.36'
    const iphone =
      'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148'
    const android = 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/141.0'

    expect(deviceLabel(mac)).toBe('Mac')
    expect(deviceLabel(iphone)).toBe('iPhone')
    expect(deviceLabel(android)).toBe('Android')
    expect(deviceLabel('Mozilla/5.0 (Windows NT 10.0; Win64; x64)')).toBe('Windows')
    expect(deviceLabel('something else')).toBeNull()
  })
})
