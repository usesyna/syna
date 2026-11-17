/*
 * The setup in progress, kept in the browser so that leaving and coming back
 * finds it as it was. Secrets are never kept here: once typed they go to the
 * server, which stores them encrypted.
 */

const PREFIX = 'syna.sources.setup.'

export function setupKey(workspaceId: string, connector: string, draftId?: string): string {
  return draftId ? `${PREFIX}draft.${draftId}` : `${PREFIX}new.${workspaceId}.${connector}`
}

export function readSetup<T>(key: string): Partial<T> | null {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as Partial<T>) : null
  } catch {
    return null
  }
}

export function writeSetup<T>(key: string, value: T): void {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // storage unavailable: the setup still works, it is just not remembered
  }
}

export function clearSetup(key: string): void {
  try {
    localStorage.removeItem(key)
  } catch {
    // storage unavailable
  }
}
