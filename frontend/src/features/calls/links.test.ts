import { describe, expect, it } from 'vitest'
import { hostOf, parseHosts, safeCallHref, templateHost, templateProblem } from './links'

describe('safeCallHref', () => {
  it('opens https links only', () => {
    expect(safeCallHref('https://meet.jit.si/syna-abc')).toBe('https://meet.jit.si/syna-abc')
    expect(safeCallHref('http://meet.jit.si/syna-abc')).toBeUndefined()
    expect(safeCallHref('javascript:alert(1)')).toBeUndefined()
    expect(safeCallHref('data:text/html,hi')).toBeUndefined()
    expect(safeCallHref('https://user:pw@zoom.us/j/1')).toBeUndefined()
    expect(safeCallHref('not a link')).toBeUndefined()
  })
})

describe('hostOf', () => {
  it('names where a link leads', () => {
    expect(hostOf('https://US02web.zoom.us/j/1?pwd=x')).toBe('us02web.zoom.us')
    expect(hostOf('nonsense')).toBeNull()
  })
})

describe('templateProblem', () => {
  it('accepts an https address with one room in the path or the query', () => {
    expect(templateProblem('https://meet.jit.si/{room}')).toBeNull()
    expect(templateProblem('https://video.example.com:8443/join?room={room}')).toBeNull()
  })

  it.each([
    ['http://meet.jit.si/{room}', 'not_https'],
    ['javascript:alert(1)//{room}', 'not_https'],
    ['https://meet.jit.si/static', 'room'],
    ['https://meet.jit.si/{room}/{room}', 'room'],
    ['https://meet.jit.si/x#{room}', 'room'],
    ['https://{room}.meet.jit.si/', 'host'],
    ['https://user:pw@meet.jit.si/{room}', 'host'],
    ['https://meet.jit.si/{room}?name={conversation}', 'placeholder'],
    ['https://meet.jit.si/{room} now', 'unsafe'],
    [`https://meet.jit.si/${'a'.repeat(300)}{room}`, 'too_long'],
  ])('refuses %s', (template, problem) => {
    expect(templateProblem(template)).toBe(problem)
  })

  it('tells the host of a valid template only', () => {
    expect(templateHost('https://meet.jit.si/{room}')).toBe('meet.jit.si')
    expect(templateHost('https://meet.jit.si/')).toBeNull()
  })
})

describe('parseHosts', () => {
  it('reads a list typed by hand', () => {
    expect(parseHosts(' Zoom.us, meet.google.com\nzoom.us;teams.microsoft.com. ')).toEqual([
      'zoom.us',
      'meet.google.com',
      'teams.microsoft.com',
    ])
    expect(parseHosts('  ')).toEqual([])
  })
})
