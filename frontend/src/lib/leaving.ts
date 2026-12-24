const warn = (event: BeforeUnloadEvent) => event.preventDefault()
let saving = 0

/** Asks before the tab closes or reloads while a change is still on its way to the server. */
export function warnUntilSaved(work: Promise<unknown>): void {
  if (saving++ === 0) window.addEventListener('beforeunload', warn)
  const done = () => {
    if (--saving === 0) window.removeEventListener('beforeunload', warn)
  }
  void work.then(done, done)
}
