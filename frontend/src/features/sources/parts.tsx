import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { TriangleAlert, Wrench } from 'lucide-react'
import type { Level, Project } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { iconSm } from '@/components/ui/icon'
import { columnClass } from '@/features/shell/column'
import { cn } from '@/lib/cn'
import { formatDateTime, formatRelative } from '@/lib/format'
import type { Connection, Connector } from './api'
import { connectorLook } from './connectors'
import { useSay } from './codes'
import { HEALTH_TONE, healthKind, pauseReason } from './health'
import type { HealthKind } from './health'

/** The current time, ticking every 30 seconds, for "3 minutes ago" to stay right. */
export function useNow(interval = 30_000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), interval)
    return () => window.clearInterval(timer)
  }, [interval])
  return now
}

/** The side padding of every sources page, so rows can run to the edges of the sheet. */
export const gutter = 'px-4 sm:px-8'

/**
 * The frame of a sources page, like the other lists of the shell: the title on
 * the left under the top bar, an optional control beside it, then the content.
 * The content is not padded, so lists can run edge to edge; add `gutter` to
 * what should line up with the title.
 */
export function SourcesFrame({
  title,
  eyebrow,
  lead,
  leading,
  meta,
  aside,
  className,
  children,
}: {
  title: ReactNode
  eyebrow?: ReactNode
  lead?: ReactNode
  /** Before the title, such as the glyph of the connector. */
  leading?: ReactNode
  /** Under the title, before the lead. */
  meta?: ReactNode
  /** Beside the title on wide screens, under it on a phone, such as a search field. */
  aside?: ReactNode
  /** A narrower column, for a form. */
  className?: string
  children?: ReactNode
}) {
  return (
    <div className={cn('pb-16', columnClass, className)}>
      <header className={cn(gutter, 'flex flex-wrap items-start gap-x-6 gap-y-4 pt-4 sm:pt-6')}>
        <div className="flex min-w-0 flex-1 basis-80 items-start gap-4">
          {leading}
          <div className="min-w-0">
            {eyebrow ? <p className="mb-0.5 text-sm text-fg-subtle">{eyebrow}</p> : null}
            <h1 className="font-display text-3xl leading-tight font-bold tracking-display text-balance">
              {title}
            </h1>
            {meta ? (
              <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-fg-muted">
                {meta}
              </div>
            ) : null}
            {lead ? <p className="mt-1.5 max-w-[62ch] text-fg-muted">{lead}</p> : null}
          </div>
        </div>
        {aside ? (
          <div className="flex shrink-0 items-center gap-2 max-sm:w-full">{aside}</div>
        ) : null}
      </header>
      {children ? <div className="mt-6">{children}</div> : null}
    </div>
  )
}

/** "3 minutes ago", with the exact time on hover. */
export function When({ value, now }: { value: string; now: number }) {
  const { i18n } = useTranslation()
  return (
    <time dateTime={value} title={formatDateTime(value, i18n.language)}>
      {formatRelative(value, i18n.language, now)}
    </time>
  )
}

/** The glyph of a connector on a soft tile of its hue. */
export function ConnectorGlyph({
  connector,
  size = 'md',
  className,
}: {
  connector: string
  size?: 'sm' | 'md' | 'lg'
  className?: string
}) {
  const { icon: Icon, vars } = connectorLook(connector)
  return (
    <span
      aria-hidden
      className={cn(
        vars,
        'grid shrink-0 place-items-center bg-(--source-soft) text-(--source)',
        size === 'lg'
          ? 'size-10 rounded-md'
          : size === 'md'
            ? 'size-8 rounded-sm'
            : 'size-7 rounded-sm',
        className,
      )}
    >
      <Icon className={size === 'lg' ? 'size-5 stroke-[1.5]' : undefined} />
    </span>
  )
}

/** The name of a connector: the localized one for first-party connectors. */
export function useConnectorName() {
  const { t } = useTranslation('sources')
  return (key: string, fallback?: string | null) =>
    t(`connectors.${key}.name`, { defaultValue: fallback ?? key })
}

export function useConnectorDescription() {
  const { t } = useTranslation('sources')
  return (connector: Connector) =>
    t(`connectors.${connector.key}.description`, { defaultValue: connector.description })
}

const dotTone = {
  neutral: 'bg-fg-subtle',
  working: 'bg-secondary',
  success: 'bg-success',
  danger: 'bg-danger',
} as const

/** A small dot that says how a connection is; it breathes while an import runs. */
export function HealthDot({ kind, className }: { kind: HealthKind; className?: string }) {
  const tone = HEALTH_TONE[kind]
  return (
    <span aria-hidden className={cn('relative inline-flex size-2 shrink-0', className)}>
      {kind === 'running' ? (
        <span
          className={cn(
            'absolute inset-0 rounded-full opacity-60 motion-safe:animate-ping',
            dotTone[tone],
          )}
        />
      ) : null}
      <span
        className={cn(
          'relative inline-flex size-2 rounded-full',
          kind === 'draft' ? 'border-[1.5px] border-dashed border-fg-subtle' : dotTone[tone],
        )}
      />
    </span>
  )
}

/** The state of a connection in a few words. */
export function HealthLabel({ connection }: { connection: Connection }) {
  const { t } = useTranslation('sources')
  const kind = healthKind(connection)
  const tone = HEALTH_TONE[kind]
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 text-xs font-medium whitespace-nowrap',
        tone === 'danger' ? 'text-danger-text' : tone === 'working' ? 'text-fg' : 'text-fg-muted',
      )}
    >
      <HealthDot kind={kind} />
      {t(`health.short.${kind}`)}
    </span>
  )
}

/** The health of a connection in a sentence, in the language of the interface. */
export function useHealthSentence() {
  const { t } = useTranslation('sources')
  const say = useSay()
  return (connection: Connection): string => {
    const kind = healthKind(connection)
    if (kind === 'paused') {
      // A pause says why in the reader's language when the engine wrote it; a person's pause says no more.
      const reason = pauseReason(connection)
      const { sentence_code: code, sentence_params: params } = connection.health
      return (reason && say(code, params, reason)) || t('health.sentence.paused')
    }
    return t(`health.sentence.${kind}`)
  }
}

/** What went wrong and what to do about it. The words come from the connector. */
export function ProblemNote({
  problem,
  className,
  children,
}: {
  problem: {
    code: string
    message: string
    fix: string | null
    /** The codes of the two sentences and the values they state, to say them in this language. */
    message_code?: string | null
    fix_code?: string | null
    params?: Record<string, unknown> | null
  }
  className?: string
  children?: ReactNode
}) {
  const { t } = useTranslation('sources')
  const say = useSay()
  return (
    <div
      role="note"
      className={cn(
        'grid gap-1 rounded-md bg-danger-soft px-3 py-2.5 text-sm leading-snug',
        className,
      )}
    >
      <p className="flex items-start gap-2 font-semibold text-danger-text">
        <TriangleAlert aria-hidden className={cn(iconSm, 'mt-0.5')} />
        <span>
          {t(`problems.${problem.code}`, { defaultValue: t('problems.source_error') })}
          {problem.message ? (
            <span className="font-normal text-fg">
              {' '}
              {say(problem.message_code, problem.params, problem.message)}
            </span>
          ) : null}
        </span>
      </p>
      {problem.fix ? (
        <p className="flex items-start gap-2 text-fg-muted">
          <Wrench aria-hidden className={cn(iconSm, 'mt-0.5 text-fg-subtle')} />
          <span>{say(problem.fix_code, problem.params, problem.fix)}</span>
        </p>
      ) : null}
      {children ? <div className="mt-1.5 flex flex-wrap gap-2 pl-5.5">{children}</div> : null}
    </div>
  )
}

/** Where a connection imports: the project and the level, or its rules for a source of the
 * whole instance, which has no project of its own. */
export function TargetLine({
  connection,
  projects,
  levels,
}: {
  connection: Pick<Connection, 'project_id' | 'level_rank' | 'private'> &
    Partial<Pick<Connection, 'scope'>>
  projects: Project[]
  levels: Level[]
}) {
  const { t } = useTranslation('sources')
  const project = projects.find((item) => item.id === connection.project_id)
  const level = levels.find((item) => item.rank === connection.level_rank)
  return (
    <span className="inline-flex min-w-0 items-center gap-2">
      <span className="truncate">
        {project?.name ??
          (connection.scope === 'instance' ? t('target.byRules') : t('target.unknownProject'))}
      </span>
      {level ? <LevelTag level={level} /> : null}
      {connection.private ? (
        <span className="text-xs whitespace-nowrap text-fg-subtle">{t('target.onlyYou')}</span>
      ) : null}
    </span>
  )
}
