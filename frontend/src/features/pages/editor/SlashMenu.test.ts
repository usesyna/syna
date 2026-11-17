import { describe, expect, it } from 'vitest'
import { shortcutLabel } from './SlashMenu'

describe('shortcutLabel', () => {
  it('writes shortcuts as the palette does on Apple devices', () => {
    expect(shortcutLabel('⌘-Alt-1', true)).toBe('⌘⌥1')
    expect(shortcutLabel('⌘-Shift-7', true)).toBe('⌘⇧7')
    expect(shortcutLabel('⌘-Alt-c', true)).toBe('⌘⌥C')
  })

  it('joins the keys with a plus elsewhere', () => {
    expect(shortcutLabel('Ctrl-Alt-1', false)).toBe('Ctrl+Alt+1')
    expect(shortcutLabel('Ctrl-Alt-c', false)).toBe('Ctrl+Alt+C')
  })
})
