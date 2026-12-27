import { X } from 'lucide-react'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstance } from '@/api/hooks'
import { router } from '@/app/router'
import { IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { framed } from '@/lib/frame'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { appLink, pageToOpen } from './model'

const DISMISSED = 'syna.open-in-app'
// A phone, held either way.
const PHONE = '(hover: none) and (max-width: 640px), (hover: none) and (max-height: 480px)'
// Conversations and Ask, where one writes at the bottom of the page.
const WRITING = /^\/(messages|w\/[^/]+\/(c|ask))(\/|$)/

/**
 * On a phone, the page that is open can be opened in the app instead. Said once, small: it
 * goes away at the next page or as soon as the person writes, and for good when dismissed.
 * Never over what one writes in.
 */
export function OpenInApp() {
  const { t } = useTranslation('app')
  const { t: tCommon } = useTranslation()
  const phone = useMediaQuery(PHONE)
  // Where the page is now, also while nothing is shown yet.
  const path = useSyncExternalStore(
    (changed) => router.subscribe(changed),
    () => (WRITING.test(router.state.location.pathname) ? null : pageToOpen(router.state.location)),
  )
  const [gone, setGone] = useState(
    () => framed || !path || localStorage.getItem(DISMISSED) !== null,
  )
  // Public pages ask nothing of the instance: there it is never shown.
  const contract = useInstance({ enabled: phone && !gone }).data?.app_contract
  const shown = phone && contract != null && !gone

  useEffect(() => {
    if (!shown) return
    const start = router.state.location.pathname
    const first = pageToOpen(router.state.location)
    const leave = router.subscribe(({ location }) => {
      // The first page may still be settling on its own address.
      if (location.pathname !== start && pageToOpen(location) !== first) setGone(true)
    })
    const onFocus = ({ target }: FocusEvent) => {
      if (target instanceof HTMLElement && target.matches('input, textarea, [contenteditable]'))
        setGone(true)
    }
    document.addEventListener('focusin', onFocus)
    return () => {
      leave()
      document.removeEventListener('focusin', onFocus)
    }
  }, [shown])

  if (!shown || !path) return null
  return (
    <aside
      aria-label={t('open.label')}
      className="glass fixed inset-x-3 bottom-[calc(var(--space-3)+var(--bottom-inset))] z-(--z-toast) flex min-h-12 items-center gap-1 rounded-lg pr-1.5 pl-4 text-sm anim-pop"
    >
      <span className="min-w-0 flex-1">{t('open.question')}</span>
      <a
        href={appLink(`${window.location.origin}${path}`)}
        onClick={() => setGone(true)}
        className="grid h-11 place-items-center rounded-md px-3 font-semibold text-secondary-text outline-none focus-visible:shadow-focus"
      >
        {t('open.action')}
      </a>
      <IconButton
        label={tCommon('ui.dismiss')}
        tooltip={false}
        icon={<X aria-hidden className={iconSm} />}
        className="size-11"
        onClick={() => {
          localStorage.setItem(DISMISSED, '1')
          setGone(true)
        }}
      />
    </aside>
  )
}
