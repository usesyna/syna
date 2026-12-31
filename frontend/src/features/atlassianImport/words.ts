import type { TFunction } from 'i18next'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import i18n from '@/i18n'

type T = TFunction<'atlassianImport'>
type Lookup = (key: string, options: object) => string

const MISSING = '\u0000missing'

/** Why an import stopped, from the code its job left. */
export function stopReason(code: string | null | undefined, t: T, canResume = true): string {
  const known = code === 'unexpected' ? null : code
  return (t as unknown as Lookup)(`reasons.${known}`, {
    defaultValue: t(canResume ? 'reasons.unexpected' : 'reasons.unexpected_unread'),
  })
}

export function atlassianErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code?.startsWith('atlassian_import.')) {
    const lookup = i18n.getFixedT(null, 'atlassianImport') as unknown as Lookup
    const said = lookup(`reasons.${error.code.slice('atlassian_import.'.length)}`, {
      defaultValue: MISSING,
    })
    if (said !== MISSING) return said
  }
  return errorMessage(error)
}

/** What a kind of the source is called; one this app does not know yet keeps its own name. */
export function kindName(kind: string, t: T): string {
  return (t as unknown as Lookup)(`kinds.${kind}`, { defaultValue: kind.replaceAll('_', ' ') })
}

/** "Comment on Launch plan": what something is, by the page it is on. */
export function onPage(kind: string, title: string, t: T): string {
  return (t as unknown as Lookup)(`on.${kind}`, {
    title,
    defaultValue: `${kindName(kind, t)}: ${title}`,
  })
}

/** What stands for the name of something nobody may be told the name of, or which has none;
 * its id for the kinds that are known by it. */
export function unnamed(kind: string, id: string, t: T): string {
  return (t as unknown as Lookup)(`unnamed.${kind}`, { defaultValue: id })
}
