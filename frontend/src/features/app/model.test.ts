import { describe, expect, it } from 'vitest'
import { appCallback, appRequest, refusalOf, serverAddress, signsInForApp } from './model'

describe('serverAddress', () => {
  it('completes what people type', () => {
    expect(serverAddress(' syna.example.com ')).toBe('https://syna.example.com')
    expect(serverAddress('https://Syna.example.com/w/acme?x=1')).toBe('https://syna.example.com')
    expect(serverAddress('syna.example.com:8443')).toBe('https://syna.example.com:8443')
  })
  it('refuses what cannot be a server', () => {
    for (const typed of ['', 'syna', 'my server', 'https://', 'https://me:secret@syna.example.com'])
      expect(serverAddress(typed)).toBeNull()
  })
})

describe('refusalOf', () => {
  it('tells an older server, a newer one and one with the app turned off', () => {
    expect(refusalOf(1)).toBeNull()
    expect(refusalOf('missing')).toBe('old')
    expect(refusalOf(undefined)).toBe('old')
    expect(refusalOf(2)).toBe('new')
    expect(refusalOf(null)).toBe('off')
  })
})

describe('appRequest', () => {
  const good = { challenge: 'c'.repeat(43), state: 's'.repeat(43), name: 'iPhone', platform: 'ios' }
  it('reads a whole request', () => {
    expect(appRequest(new URLSearchParams(good))).toEqual(good)
  })
  it('refuses one with a part missing or wrong', () => {
    for (const wrong of [{ challenge: 'x' }, { state: '' }, { name: ' ' }, { platform: 'windows' }])
      expect(appRequest(new URLSearchParams({ ...good, ...wrong }))).toBeNull()
  })
  it('answers with the code only when there is one', () => {
    expect(appCallback('s', 'c')).toBe('syna://signed-in?code=c&state=s')
    expect(appCallback('s')).toBe('syna://signed-in?state=s')
  })
})

describe('signsInForApp', () => {
  it('names the app only when a sign-in returns to its question', () => {
    const query = `challenge=${'c'.repeat(43)}&state=${'s'.repeat(43)}&name=iPhone&platform=ios`
    expect(signsInForApp(`/app/authorize?${query}`)).toEqual({ for_app: 'c'.repeat(43) })
    for (const next of [null, '/', `/w/acme?${query}`, '/app/authorize?challenge=x'])
      expect(signsInForApp(next)).toEqual({})
  })
})
