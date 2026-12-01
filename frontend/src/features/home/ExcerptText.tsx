import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { usePage } from '@/features/pages/api'

// References as messages write them (backend messaging/references.py).
const REFERENCE =
  /\[\[(?:(user|channel|page|whiteboard|memory):([0-9a-fA-F-]{36})|(everyone|here|syna))\]\]/g
// A reference the excerpt cut in two at its end.
const CUT_REFERENCE = /\[\[[^\]]*\]?$/

/** The server leaves only pages this person can read in an excerpt: their titles are theirs. */
function PageTitle({ pageId }: { pageId: string }) {
  const { t } = useTranslation('home')
  const page = usePage(pageId)
  return page.data ? page.data.title || t('recent.untitled') : t('excerpt.page')
}

/**
 * A message excerpt read as text inside a link: references show as names, never as their
 * codes. Pages show their titles; other references a word for what they are.
 */
export function ExcerptText({ text }: { text: string }) {
  const { t } = useTranslation('home')
  const body = text.replace(CUT_REFERENCE, '…')
  const parts: ReactNode[] = []
  let last = 0
  for (const match of body.matchAll(REFERENCE)) {
    const [whole, kind, id, broadcast] = match
    parts.push(body.slice(last, match.index))
    parts.push(
      broadcast === 'syna' ? (
        '@Syna'
      ) : broadcast ? (
        `@${broadcast}`
      ) : kind === 'page' ? (
        <PageTitle key={match.index} pageId={id!.toLowerCase()} />
      ) : (
        t(`excerpt.${kind as 'user' | 'channel' | 'whiteboard' | 'memory'}`)
      ),
    )
    last = match.index + whole.length
  }
  parts.push(body.slice(last))
  return <>{parts}</>
}
