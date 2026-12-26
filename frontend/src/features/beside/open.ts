import { useMe } from '@/api/hooks'
import { framed } from '@/lib/frame'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { openFirst } from './actions'
import { besideReady, readBeside, setMode, startBeside, tell, WIDE } from './store'

/** Pages, rows, databases, whiteboards and conversations: what is worth a half of its own. */
const OPENS =
  /^\/(w\/[^/]+\/p\/[^/]+\/(pages|whiteboards)\/[^/]+|messages\/[^/]+|w\/[^/]+\/c\/[^/]+)\/?$/

/** Every other place of the app. */
const INSIDE = /^\/(w|messages|settings)(\/|$)/

export const opensBeside = (path: string) => OPENS.test(path.split(/[?#]/)[0]!)

function openBeside(userId: string, path: string) {
  const mode = readBeside()?.mode
  if (mode === 'alone') return openFirst(path)
  // On its way out: it stays, and shows this.
  if (mode) setMode(undefined)
  if (framed || (readBeside() && besideReady())) tell({ type: 'open', path })
  else startBeside(userId, path)
}

/** Opens a page of the app in the other half; null where there is room for one only. */
export function useOpenBeside(): ((path: string) => void) | null {
  const wide = useMediaQuery(WIDE)
  const userId = useMe().data?.user.id
  if (!userId || !(wide || framed)) return null
  return (path) => openBeside(userId, path)
}

let modified = false

/**
 * Whether the click being handled asks for the other half, with ⌥ or Alt: for what opens
 * with a button instead of a link, such as a row of a database.
 */
export const clickedBeside = () => modified

const asksBeside = (event: MouseEvent) =>
  event.altKey && !event.metaKey && !event.ctrlKey && !event.shiftKey && event.button === 0

/** ⌥ click on a link opens it in the other half, wherever the link is. */
export function listenForClicks(userId: string): () => void {
  const onClick = (event: MouseEvent) => {
    modified = asksBeside(event) && (framed || window.matchMedia(WIDE).matches)
    if (!modified) return
    setTimeout(() => (modified = false))
    const link = event.target instanceof Element ? event.target.closest('a') : null
    if (!link?.href) return
    const { origin, pathname, search, hash } = new URL(link.href)
    if (origin !== window.location.origin || !(opensBeside(pathname) || INSIDE.test(pathname)))
      return
    event.preventDefault()
    event.stopPropagation()
    const path = `${pathname}${search}${hash}`
    // What has no half of its own opens as usual: left alone, the browser would download it.
    if (opensBeside(pathname)) openBeside(userId, path)
    else if (framed) tell({ type: 'open', path })
    else openFirst(path)
  }
  window.addEventListener('click', onClick, true)
  return () => window.removeEventListener('click', onClick, true)
}
