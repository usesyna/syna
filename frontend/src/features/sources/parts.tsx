import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { TriangleAlert, Wrench } from 'lucide-react'
import type { Level, Project } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { formatDateTime, formatRelative } from '@/lib/format'
import type { Connection, Connector } from './api'
import { connectorLook } from './connectors'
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
  size?: 'md' | 'lg'
  className?: string
}) {
  const { icon: Icon, vars } = connectorLook(connector)
  return (
    <span
      aria-hidden
      className={cn(
        vars,
        'grid shrink-0 place-items-center rounded-sm bg-(--source-soft) text-(--source)',
        size === 'lg' ? 'size-10' : 'size-8',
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
  return (connection: Connection): string => {
    const kind = healthKind(connection)
    if (kind === 'paused') return pauseReason(connection) ?? t('health.sentence.paused')
    return t(`health.sentence.${kind}`)
  }
}

/** What went wrong and what to do about it. The words come from the connector. */
export function ProblemNote({
  problem,
  className,
  children,
}: {
  problem: { code: string; message: string; fix: string | null }
  className?: string
  children?: ReactNode
}) {
  const { t } = useTranslation('sources')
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
          {problem.message ? <span className="font-normal text-fg"> {problem.message}</span> : null}
        </span>
      </p>
      {problem.fix ? (
        <p className="flex items-start gap-2 text-fg-muted">
          <Wrench aria-hidden className={cn(iconSm, 'mt-0.5 text-fg-subtle')} />
          <span>{problem.fix}</span>
        </p>
      ) : null}
      {children ? <div className="mt-1.5 flex flex-wrap gap-2 pl-5.5">{children}</div> : null}
    </div>
  )
}

/** Where a connection imports: the project and the level. */
export function TargetLine({
  connection,
  projects,
  levels,
}: {
  connection: Pick<Connection, 'project_id' | 'level_rank' | 'private'>
  projects: Project[]
  levels: Level[]
}) {
  const { t } = useTranslation('sources')
  const project = projects.find((item) => item.id === connection.project_id)
  const level = levels.find((item) => item.rank === connection.level_rank)
  return (
    <span className="inline-flex min-w-0 items-center gap-2">
      <span className="truncate">{project?.name ?? t('target.unknownProject')}</span>
      {level ? <LevelTag level={level} /> : null}
      {connection.private ? (
        <span className="text-xs whitespace-nowrap text-fg-subtle">{t('target.onlyYou')}</span>
      ) : null}
    </span>
  )
}
