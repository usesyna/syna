import { describe, expect, it } from 'vitest'
import { settled } from './markdown'

describe('settled', () => {
  it('keeps text without a table', () => {
    expect(settled('One [1].\n\nTwo')).toBe('One [1].\n\nTwo')
  })

  it('holds back a table that has no separator row yet', () => {
    expect(settled('Intro\n\n| a | b |')).toBe('Intro\n')
    expect(settled('Intro\n\n| a | b |\n|--')).toBe('Intro\n')
  })

  it('holds back a row cut short, keeps a finished one', () => {
    expect(settled('| a | b |\n|---|---|\n| x | y |\n| z')).toBe('| a | b |\n|---|---|\n| x | y |')
    expect(settled('| a | b |\n|---|---|\n| x | y |')).toBe('| a | b |\n|---|---|\n| x | y |')
  })
})
