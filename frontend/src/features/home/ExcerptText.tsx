import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { usePage } from '@/features/pages/api'

// References as messages write them (backend messaging/references.py).
const REFERENCE =
  /\[\[(?:(user|channel|page|whiteboard|memory):([0-9a-fA-F-]{36})|(everyone|here|syna))\]\]/g
const KINDS = ['user:', 'channel:', 'page:', 'whiteboard:', 'memory:']
const BROADCASTS = ['everyone]]', 'here]]', 'syna]]']

const UUID = 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx'

/** Whether text starts a UUID as a reference writes it, with one closing bracket at most. */
function uuidPrefix(text: string): boolean {
  const id = text.length > UUID.length ? text.slice(0, UUID.length) : text
  if (text.length > UUID.length && text.slice(UUID.length) !== ']') return false
  return [...id].every((char, index) =>
    UUID[index] === '-' ? char === '-' : /[0-9a-fA-F]/.test(char),
  )
}

/** The excerpt without a reference its end cut in two; other text with brackets stays. */
function withoutCutReference(text: string): string {
  const start = text.lastIndexOf('[[')
  const rest = start < 0 ? '' : text.slice(start + 2)
  const cut =
    rest !== '' &&
    !rest.includes(']]') &&
    (KINDS.some(
      (kind) =>
        kind.startsWith(rest) || (rest.startsWith(kind) && uuidPrefix(rest.slice(kind.length))),
    ) ||
      BROADCASTS.some((broadcast) => broadcast.startsWith(rest)))
  return cut ? `${text.slice(0, start)}…` : text
}

/**
 * The server leaves only pages this person can read in an excerpt: their titles are theirs.
 * A page they can no longer open, or one in the trash, keeps no title from before.
 */
function PageTitle({ pageId }: { pageId: string }) {
  const { t } = useTranslation('home')
  const page = usePage(pageId)
  return page.data && !page.isError && !page.data.trashed_at
    ? page.data.title || t('recent.untitled')
    : t('excerpt.page')
}

/**
 * A message excerpt read as text inside a link: references show as names, never as their
 * codes. Pages show their titles; other references a word for what they are.
 */
export function ExcerptText({ text }: { text: string }) {
  const { t } = useTranslation('home')
  const body = withoutCutReference(text)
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
