import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'

/**
 * The sentences of the engine of connections come with a stable code and the
 * values they state, so they can be said in the language of the reader. A
 * sentence written by a connector keeps its text (`connection.from_connector`),
 * and so does one recorded before codes existed (no code) or one this app does
 * not know yet: the server's own words are the fallback, never a blank.
 */
export const FROM_CONNECTOR = 'connection.from_connector'

/** Every code of a sentence the engine writes (message, fix, health, state, run, delivery, check). */
export const CONNECTION_CODES = [
  'connection.health.draft',
  'connection.health.paused',
  'connection.health.stopped',
  'connection.health.importing',
  'connection.health.last_failed',
  'connection.health.ready',
  'connection.health.waiting',
  'connection.health.up_to_date',
  'connection.state.paused_manually',
  'connection.state.being_removed',
  'connection.state.owner_cannot_add',
  'connection.state.owner_lost_access',
  'connection.state.sample',
  'connection.run.finished',
  'connection.run.summary',
  'connection.run.nothing_to_pull',
  'connection.run.paused',
  'connection.run.settings_changed',
  'connection.run.taken_over',
  'connection.run.worker_stopped',
  'connection.delivery.processed',
  'connection.delivery.nothing_to_import',
  'connection.delivery.duplicate',
  'connection.delivery.dropped',
  'connection.delivery.retry_later',
  'connection.delivery.sender_refused',
  'connection.delivery.sender_unverified',
  'connection.item.invalid',
  'connection.item.unreadable',
  'connection.item_not_stored',
  'connection.check.discovered',
  'connection.check.nothing_found',
  'connection.check.estimate_unknown',
  'connection.check.estimate',
  'connection.connector_missing',
  'connection.secrets_unreadable',
  'connection.destination_blocked',
  'connection.invalid_input',
  'connection.internal_error',
  'connection.source_timeout',
  'connection.repeated_failures',
  'connection.fix.enter_credentials',
  'connection.fix.grant_access',
  'connection.fix.correct_settings',
  'connection.fix.resumes_on_its_own',
  'connection.fix.retried_on_its_own',
  'connection.fix.retry_later_check_settings',
  'connection.fix.retry_later_see_log',
  'connection.fix.install_connector',
  'connection.fix.enter_credentials_again',
  'connection.fix.allow_destination',
  'connection.fix.check_source_reachable',
  'connection.fix.check_the_change',
  'connection.fix.item_not_stored',
] as const

type Params = Record<string, unknown> | null | undefined

const MISSING = '\u0000missing'

/** The values a sentence states, as text or numbers: what the translation can interpolate. */
function plain(params: Params): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  for (const [key, value] of Object.entries(params ?? {})) {
    if (typeof value === 'string' || typeof value === 'number') out[key] = value
  }
  return out
}

function names(fields: unknown): string {
  if (!Array.isArray(fields)) return ''
  return fields
    .map((field) =>
      typeof field === 'string'
        ? field
        : field && typeof field === 'object' && 'field' in field
          ? String((field as { field: unknown }).field)
          : '',
    )
    .filter(Boolean)
    .join(', ')
}

type Say = (code: string | null | undefined, params: Params, fallback?: string | null) => string

function summary(t: TFunction<'sources'>, params: Params, locale: string): string | null {
  const values = (params ?? {}) as Record<string, unknown>
  const count = (key: string) => (typeof values[key] === 'number' ? (values[key] as number) : null)
  if (count('created') === null || count('failed') === null) return null
  const parts = (['created', 'updated', 'deleted'] as const)
    .filter((key) => (count(key) ?? 0) > 0)
    .map((key) => t(`codes.connection.run.summary.${key}`, { count: count(key) ?? 0 }))
  const joined = new Intl.ListFormat(locale, { style: 'long', type: 'conjunction' }).format(parts)
  const text = parts.length
    ? t('codes.connection.run.summary.items', { parts: joined })
    : t('codes.connection.run.summary.none')
  const failed = count('failed') ?? 0
  return failed > 0
    ? `${text} ${t('codes.connection.run.summary.failed', { count: failed })}`
    : text
}

/**
 * Says a coded sentence in the language of the interface. Sentences that hold
 * another (a pause that quotes the last failure) say it too.
 */
export function makeSay(t: TFunction<'sources'>, locale: string): Say {
  const say: Say = (code, params, fallback) => {
    const text = fallback ?? ''
    if (!code || code === FROM_CONNECTOR) return text
    const values = (params ?? {}) as Record<string, unknown>
    const extra: Record<string, string | number> = {}
    switch (code) {
      case 'connection.run.summary':
        return summary(t, params, locale) ?? text
      case 'connection.repeated_failures':
        extra.last = say(
          values.last_message_code as string | undefined,
          values.last_params as Params,
          String(values.last_message ?? ''),
        )
        break
      case 'connection.delivery.retry_later':
        extra.cause = say(values.cause_code as string | undefined, {}, String(values.cause ?? ''))
        break
      case 'connection.health.stopped':
      case 'connection.health.last_failed': {
        const inner = values.problem_params as Params
        extra.message = say(
          values.message_code as string | undefined,
          inner,
          String(values.message ?? ''),
        )
        extra.fix = values.fix
          ? ` ${say(values.fix_code as string | undefined, inner, String(values.fix))}`
          : ''
        break
      }
      case 'connection.invalid_input':
      case 'connection.item.invalid':
        extra.fields = names(values.fields)
        break
      case 'connection.check.estimate':
        extra.count = Number(values.items ?? 0)
        break
    }
    const lookup = t as unknown as (key: string, options: object) => string
    const said = lookup(`codes.${code}`, { ...plain(params), ...extra, defaultValue: MISSING })
    return said === MISSING ? text : said
  }
  return say
}

/** The hook for components: `say(code, params, serverSentence)`. */
export function useSay(): Say {
  const { t, i18n } = useTranslation('sources')
  return makeSay(t, i18n.language)
}
