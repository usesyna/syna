import { describe, expect, it } from 'vitest'
import { SHRUG, matchCommands, mergeCommands, parseCommand, slashQuery, withShrug } from './parse'
import type { CommandInfo } from './parse'

const command = (name: string, source: CommandInfo['source'] = 'bot'): CommandInfo => ({
  name,
  description: '',
  hint: '',
  source,
})

describe('parseCommand', () => {
  it('splits the name from the arguments', () => {
    expect(parseCommand('/remind me at 5')).toEqual({ name: 'remind', args: 'me at 5' })
    expect(parseCommand('/help')).toEqual({ name: 'help', args: '' })
    expect(parseCommand('  /topic  New plan  ')).toEqual({ name: 'topic', args: 'New plan' })
  })

  it('keeps line breaks in the arguments', () => {
    expect(parseCommand('/note one\ntwo')).toEqual({ name: 'note', args: 'one\ntwo' })
  })

  it('leaves alone what is not a command', () => {
    expect(parseCommand('hello /remind')).toBeNull()
    expect(parseCommand('/')).toBeNull()
    expect(parseCommand('/Remind')).toBeNull()
    expect(parseCommand('//comment')).toBeNull()
    expect(parseCommand('/usr/bin')).toBeNull()
  })
})

describe('slashQuery', () => {
  it('opens only while a name is being typed at the start', () => {
    expect(slashQuery('/')).toBe('')
    expect(slashQuery('/re')).toBe('re')
    expect(slashQuery('/remind me')).toBeNull()
    expect(slashQuery('hi /re')).toBeNull()
    expect(slashQuery('')).toBeNull()
  })
})

describe('matchCommands', () => {
  const list = [command('prerelease'), command('remind'), command('standup'), command('rename')]

  it('puts names that start with the query before names that contain it', () => {
    expect(matchCommands(list, 're').map((c) => c.name)).toEqual(['remind', 'rename', 'prerelease'])
    expect(matchCommands(list, 'stand').map((c) => c.name)).toEqual(['standup'])
  })

  it('lists everything for an empty query, up to the limit', () => {
    expect(matchCommands(list, '', 2)).toHaveLength(2)
  })
})

describe('mergeCommands', () => {
  it('lets a built-in win and drops a repeated bot command', () => {
    const merged = mergeCommands(
      [command('help', 'builtin')],
      [command('help'), command('poll'), command('poll')],
    )
    expect(merged.map((c) => `${c.name}:${c.source}`)).toEqual(['help:builtin', 'poll:bot'])
  })
})

describe('withShrug', () => {
  it('adds the shrug after the text', () => {
    expect(withShrug('')).toBe(SHRUG)
    expect(withShrug('no idea')).toBe(`no idea ${SHRUG}`)
  })
})
