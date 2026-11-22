const LAST_ACCOUNT = 'syna.auth.lastAccount'
const LEGACY_DRAFT_ACCOUNT = 'syna.auth.legacyDraftAccount'

export function rememberSignedInAccount(account: string) {
  try {
    if (localStorage.getItem(LEGACY_DRAFT_ACCOUNT) === null) {
      // Before auth tracked sign-ins, the signed-in shell recorded recents for each account.
      const prefix = 'syna.sidebar.recent.'
      const accounts = Object.keys(localStorage).filter((key) => key.startsWith(prefix))
      const previous = localStorage.getItem(LAST_ACCOUNT)
      const sole = accounts.length === 1 ? accounts[0]!.slice(prefix.length) : ''
      // Keep the attribution from before the upgrade, even after another account signs in.
      localStorage.setItem(LEGACY_DRAFT_ACCOUNT, previous || sole)
    }
    if (localStorage.getItem(LAST_ACCOUNT) !== account) localStorage.setItem(LAST_ACCOUNT, account)
  } catch {
    // Sign-in works even when storage is unavailable.
  }
}

export function legacyDraftAccount(): string | null {
  try {
    return localStorage.getItem(LEGACY_DRAFT_ACCOUNT) || null
  } catch {
    return null
  }
}
