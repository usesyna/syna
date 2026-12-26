import i18n from 'i18next'
import { useEffect } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { framed, setOnScreen } from '@/lib/frame'
import { focusHere, rememberFocus } from './focus'
import { listenForClicks } from './open'
import { onTold, setWhole, tell } from './store'

/** Follows the fonts, the colours and the language of the first half, set on its root element. */
function followLook(): () => void {
  const theirs = window.parent.document.documentElement
  const ours = document.documentElement
  const follow = () => {
    for (const name of ['data-palette', 'data-font']) {
      const value = theirs.getAttribute(name)
      if (value === ours.getAttribute(name)) continue
      if (value === null) ours.removeAttribute(name)
      else ours.setAttribute(name, value)
    }
    ours.style.fontSize = theirs.style.fontSize
    if (theirs.lang && theirs.lang !== ours.lang) void i18n.changeLanguage(theirs.lang)
  }
  follow()
  const observer = new MutationObserver(follow)
  observer.observe(theirs, { attributes: true })
  return () => observer.disconnect()
}

/** What the copy of the app in the half beside does for the first half. */
export function useBesideFrame(userId: string, title: string) {
  const navigate = useNavigate()
  const { pathname, search } = useLocation()

  useEffect(() => {
    if (!framed) return
    const stop = [
      followLook(),
      rememberFocus(),
      listenForClicks(userId),
      onTold((message) => {
        if (message.type === 'open') {
          void navigate(message.path)
          focusHere(true)
        } else if (message.type === 'focus') focusHere()
        else if (message.type === 'shown') {
          setOnScreen(message.shown)
          setWhole(message.alone)
        }
      }),
    ]
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'F6' || event.defaultPrevented) return
      event.preventDefault()
      tell({ type: 'cross' })
    }
    document.addEventListener('keydown', onKeyDown)
    tell({ type: 'ready' })
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      for (const end of stop) end()
    }
  }, [navigate, userId])

  useEffect(() => {
    if (framed) tell({ type: 'at', path: `${pathname}${search}`, title })
  }, [pathname, search, title])
}
