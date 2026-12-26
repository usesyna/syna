/** The name of the frame that shows the half beside. */
export const BESIDE_FRAME = 'syna-beside'

/**
 * Asks the server for a page that this app may show in a frame of its own. Sign-in, the
 * consent page and everything else never do: docker/Caddyfile and vite.config.ts hold the rule.
 */
const PARAM = 'beside'

/** True in the copy of the app that fills the half beside: see features/beside. */
export const framed = window.parent !== window && window.name === BESIDE_FRAME

/** The pages the half beside can start from. */
export const canFrame = (path: string) => /^\/(w|messages|settings)(\/|\?|$)/.test(path)

export function frameUrl(path: string): string {
  const url = new URL(path, window.location.origin)
  url.searchParams.set(PARAM, '1')
  return `${url.pathname}${url.search}${url.hash}`
}

// The router and the links people copy never see the parameter.
if (framed) {
  const url = new URL(window.location.href)
  url.searchParams.delete(PARAM)
  window.history.replaceState(window.history.state, '', url)
}

// The half beside is told each time it starts: until then nothing in it counts as seen.
let covered = framed
/**
 * Whether a person can see this page. The half beside stays in the window, hidden, while
 * there is room for one: its document does not know.
 */
export const onScreen = () => !covered && document.visibilityState === 'visible'
export function setOnScreen(shown: boolean): void {
  if (covered === !shown) return
  covered = !shown
  // Who waits for the tab to come back waits for this too.
  document.dispatchEvent(new Event('visibilitychange'))
}

/** Loads the app again, in this half only when it is one. */
export function reloadApp(): void {
  if (!framed) window.location.reload()
  else {
    const { pathname, search, hash } = window.location
    window.location.replace(frameUrl(`${pathname}${search}${hash}`))
  }
}

/** The window that leaves the app: signing out or going to another site takes both halves. */
export const appWindow = (): Window => (framed ? window.parent : window)
