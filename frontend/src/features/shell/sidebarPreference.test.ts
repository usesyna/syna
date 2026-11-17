import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  isSidebarShortcut,
  readSidebarCollapsed,
  rememberSidebarCollapsed,
} from './sidebarPreference'

function press(init: KeyboardEventInit) {
  return isSidebarShortcut(new KeyboardEvent('keydown', init))
}

describe('the sidebar preference', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it('starts open and remembers the choice of each person on their own', () => {
    expect(readSidebarCollapsed('ada')).toBe(false)
    rememberSidebarCollapsed('ada', true)
    expect(readSidebarCollapsed('ada')).toBe(true)
    expect(readSidebarCollapsed('grace')).toBe(false)
    rememberSidebarCollapsed('ada', false)
    expect(readSidebarCollapsed('ada')).toBe(false)
    expect(localStorage.getItem('syna.sidebarCollapsed.ada')).toBeNull()
  })

  it('keeps working when the browser refuses its storage', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    expect(readSidebarCollapsed('ada')).toBe(false)
    expect(() => rememberSidebarCollapsed('ada', true)).not.toThrow()
    expect(() => rememberSidebarCollapsed('ada', false)).not.toThrow()
  })
})

describe('the sidebar shortcut', () => {
  it('is ⌘\\ or Ctrl+\\, by the character or by the key', () => {
    expect(press({ key: '\\', metaKey: true })).toBe(true)
    expect(press({ key: '\\', ctrlKey: true })).toBe(true)
    // A layout that types the backslash elsewhere still has the key.
    expect(press({ key: 'ù', code: 'Backslash', metaKey: true })).toBe(true)
  })

  it('needs the modifier', () => {
    expect(press({ key: '\\' })).toBe(false)
    expect(press({ key: 'k', metaKey: true })).toBe(false)
  })
})
