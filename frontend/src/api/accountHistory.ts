const LAST_ACCOUNT = 'syna.auth.lastAccount'
const LEGACY_DRAFT_ACCOUNT = 'syna.auth.legacyDraftAccount'

export function rememberSignedInAccount(account: string) {
  try {
    if (localStorage.getItem(LEGACY_DRAFT_ACCOUNT) === null) {
      // Drafts saved before sign-ins were tracked name no owner: only an account recorded
      // before this one may claim them, never a guess from other per-account keys.
      localStorage.setItem(LEGACY_DRAFT_ACCOUNT, localStorage.getItem(LAST_ACCOUNT) ?? '')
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
