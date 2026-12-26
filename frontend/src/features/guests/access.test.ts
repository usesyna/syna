import { describe, expect, it } from 'vitest'
import { guestMay, isGuest, isWorkspaceHome, mayInviteGuests } from './access'

describe('guestMay', () => {
  const slug = 'acme'

  it('lets a guest into their conversations, notifications, account and Settings', () => {
    expect(guestMay('/w/acme/c', slug)).toBe(true)
    expect(guestMay('/w/acme/c/0b1c2d3e-aaaa-bbbb-cccc-1234567890ab', slug)).toBe(true)
    expect(guestMay('/w/acme/c/scheduled', slug)).toBe(true)
    expect(guestMay('/messages', slug)).toBe(true)
    expect(guestMay('/messages/0b1c2d3e-aaaa-bbbb-cccc-1234567890ab', slug)).toBe(true)
    expect(guestMay('/w/acme/notifications', slug)).toBe(true)
    expect(guestMay('/account', slug)).toBe(true)
    expect(guestMay('/account/security', slug)).toBe(true)
    expect(guestMay('/settings', slug)).toBe(true)
    expect(guestMay('/settings/w/acme/general', slug)).toBe(true)
    expect(guestMay('/w/acme/shared/0b1c2d3e-aaaa-bbbb-cccc-1234567890ab', slug)).toBe(true)
  })

  it('keeps every other area closed', () => {
    for (const path of [
      '/w/acme/memories',
      '/w/acme/p/atlas',
      '/w/acme/search',
      '/w/acme/people',
      '/w/acme/settings',
      '/w/acme/ask',
      '/w/acme/cx',
      '/w/acme/sharedx',
      '/admin',
    ]) {
      expect(guestMay(path, slug), path).toBe(false)
    }
  })

  it('does not mistake another workspace for this one', () => {
    expect(guestMay('/w/other/c', slug)).toBe(false)
  })
})

describe('workspace roles', () => {
  it('knows a guest and the home of a workspace', () => {
    expect(isGuest({ role: 'guest' })).toBe(true)
    expect(isGuest({ role: 'editor' })).toBe(false)
    expect(isGuest(undefined)).toBe(false)
    expect(isWorkspaceHome('/w/acme', 'acme')).toBe(true)
    expect(isWorkspaceHome('/w/acme/c', 'acme')).toBe(false)
  })
})

describe('mayInviteGuests', () => {
  it('follows the workspace setting', () => {
    const admin = { role: 'admin', guests: 'admins' } as const
    const editor = { role: 'editor', guests: 'admins' } as const
    // What the server says each needs: nobody, who manages the workspace, or the role they have.
    const may = (needed: 'admin' | 'viewer' | null) => ({ role_needed: { guests: needed } })
    expect(mayInviteGuests({ ...admin, ...may(null) }, true)).toBe(false)
    expect(mayInviteGuests({ ...admin, ...may('admin') }, true)).toBe(true)
    expect(mayInviteGuests({ ...editor, ...may('admin') }, true)).toBe(false)
    expect(mayInviteGuests({ ...editor, ...may('viewer') }, true)).toBe(true)
    expect(mayInviteGuests({ ...editor, ...may('viewer') }, false)).toBe(false)
    expect(mayInviteGuests({ role: 'guest', guests: null, ...may(null) }, true)).toBe(false)
  })
})
