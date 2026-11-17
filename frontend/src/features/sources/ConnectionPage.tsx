import { SearchX } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useParams, useSearchParams } from 'react-router'
import { isApiError } from '@/api/client'
import { useLevels, useMe, useProjects } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Count } from '@/components/ui/Badge'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { useShortcuts } from '@/features/memories/keys'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import { hasCapability, useConnection, useConnector, useUnrestricted } from './api'
import type { Connection, Connector } from './api'
import { canManage } from './access'
import { ConnectionActions } from './ConnectionActions'
import {
  ActionsSection,
  DeliveriesSection,
  RestrictedSection,
  RunsSection,
  SettingsSection,
} from './ConnectionSections'
import { abilities, healthKind } from './health'
import {
  ConnectorGlyph,
  HealthDot,
  ProblemNote,
  TargetLine,
  When,
  useConnectorName,
  useHealthSentence,
  useNow,
} from './parts'
import { sourcePaths } from './paths'
import { useConnectionOps } from './useOps'

type Tab = 'runs' | 'deliveries' | 'settings' | 'review' | 'actions'

export function ConnectionPage() {
  const { t } = useTranslation('sources')
  const { connectionId = '' } = useParams()
  const workspace = useCurrentWorkspace()
  const connection = useConnection(connectionId)
  const connector = useConnector(connection.data?.connector)
  usePageTitle(
    { label: t('title'), href: paths.sources(workspace.slug) },
    connection.data?.name ?? t('detail.loading'),
  )

  if (connection.isPending) return <DetailLoading />
  if (connection.isError) {
    if (isApiError(connection.error, 404)) {
      return (
        <div className="mx-auto w-full max-w-200 px-5 pt-12 sm:px-10">
          <EmptyState
            icon={SearchX}
            titleAs="h2"
            title={t('detail.notFoundTitle')}
            description={t('detail.notFoundBody')}
            actions={
              <Button asChild variant="primary">
                <Link to={paths.sources(workspace.slug)}>{t('done.back')}</Link>
              </Button>
            }
          />
        </div>
      )
    }
    return <LoadError error={connection.error} onRetry={connection.refetch} />
  }
  if (connection.data.state === 'draft') {
    return (
      <Navigate
        replace
        to={sourcePaths.draft(workspace.slug, connection.data.connector, connection.data.id)}
      />
    )
  }
  return <Detail connection={connection.data} connector={connector} />
}

function DetailLoading() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="mx-auto w-full max-w-240 px-5 pt-8 sm:px-10 sm:pt-12">
      <span className="sr-only">{t('ui.loading')}</span>
      <div className="flex items-center gap-3">
        <Skeleton className="size-10 rounded-sm" />
        <div className="grid flex-1 gap-2.5">
          <Skeleton className="h-5 w-56" />
          <Skeleton className="w-40" />
        </div>
      </div>
      <Skeleton className="mt-10 h-16 w-full rounded-md" />
      <div className="mt-10 grid gap-4">
        <Skeleton className="w-2/3" />
        <Skeleton className="w-1/2" />
        <Skeleton className="w-3/5" />
      </div>
    </div>
  )
}

function Detail({ connection, connector }: { connection: Connection; connector?: Connector }) {
  const { t, i18n } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const userId = useMe().data?.user.id
  const projects = useProjects(workspace.id).data ?? []
  const levels = useLevels(workspace.id).data ?? []
  const [search, setSearch] = useSearchParams()
  const now = useNow()
  const sentence = useHealthSentence()
  const connectorName = useConnectorName()(connection.connector, connection.connector_name)
  const manage = canManage(connection, { role: workspace.role, kind: workspace.kind, userId })
  const unrestricted = useUnrestricted(connection.id, manage)
  const ops = useConnectionOps()
  const can = abilities(connection)
  const { health } = connection
  const kind = healthKind(connection)
  const pull = hasCapability(connection, 'pull')
  const webhook = hasCapability(connection, 'webhook')
  const actions =
    hasCapability(connection, 'actions') &&
    connection.state === 'active' &&
    workspace.role !== 'viewer' &&
    (connector?.actions.length ?? 0) > 0

  useShortcuts(
    {
      s: () => {
        if (can.sync) ops.run(connection, 'sync')
      },
      p: () => {
        if (can.pause) ops.run(connection, 'pause')
        else if (can.resume) ops.run(connection, 'resume')
      },
    },
    manage,
  )

  const tabs: Tab[] = manage
    ? [
        ...(pull ? (['runs'] as const) : []),
        ...(webhook ? (['deliveries'] as const) : []),
        ...(unrestricted.data?.length ? (['review'] as const) : []),
        ...(actions ? (['actions'] as const) : []),
        'settings',
      ]
    : []
  const asked = search.get('tab') as Tab | null
  const tab = asked && tabs.includes(asked) ? asked : tabs[0]

  return (
    <div className="mx-auto w-full max-w-240 px-5 pt-8 pb-16 sm:px-10 sm:pt-12">
      <header className="flex flex-wrap items-start gap-x-4 gap-y-3">
        <ConnectorGlyph connector={connection.connector} size="lg" />
        <div className="min-w-0 flex-1 basis-60">
          <h1 className="font-display text-2xl leading-tight font-bold tracking-display text-balance">
            {connection.name}
          </h1>
          <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-fg-muted">
            <span>{connectorName}</span>
            <span aria-hidden className="text-fg-disabled">
              ·
            </span>
            <TargetLine connection={connection} projects={projects} levels={levels} />
            {connection.scope === 'personal' ? (
              <>
                <span aria-hidden className="text-fg-disabled">
                  ·
                </span>
                <span>{t('detail.personal')}</span>
              </>
            ) : null}
          </p>
        </div>
        {manage ? (
          <ConnectionActions connection={connection} showOpen={false} showSync size="md" />
        ) : null}
      </header>

      <section aria-label={t('detail.health')} className="mt-8 grid gap-3">
        <p
          aria-live="polite"
          className="flex items-center gap-3 font-display text-lg leading-snug font-semibold"
        >
          <HealthDot kind={kind} className="size-2.5" />
          {sentence(connection)}
        </p>
        <dl className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
          {pull ? (
            <Meta label={t('meta.lastSuccess')}>
              {health.last_success_at ? (
                <When value={health.last_success_at} now={now} />
              ) : (
                t('meta.never')
              )}
            </Meta>
          ) : null}
          {pull && connection.state === 'active' ? (
            <Meta label={t('meta.nextRun')}>
              {health.running ? (
                t('health.short.running')
              ) : health.next_sync_at ? (
                <When value={health.next_sync_at} now={now} />
              ) : (
                '—'
              )}
            </Meta>
          ) : null}
          <Meta label={t('meta.itemsLabel')}>{formatNumber(health.item_count, i18n.language)}</Meta>
          {pull ? (
            <Meta label={t('interval.label')}>
              {t('interval.every', { count: connection.sync_interval_minutes })}
            </Meta>
          ) : null}
        </dl>
        {health.problem ? (
          <ProblemNote problem={health.problem} className="mt-1">
            {manage && tab !== 'settings' && tabs.includes('settings') ? (
              <Button size="sm" onClick={() => setSearch({ tab: 'settings' }, { replace: true })}>
                {t('detail.openSettings')}
              </Button>
            ) : null}
          </ProblemNote>
        ) : null}
        {!manage ? (
          <p className="text-sm text-fg-subtle">
            {connection.scope === 'shared' ? t('detail.adminsManage') : t('detail.ownerManages')}
          </p>
        ) : null}
      </section>

      {tabs.length > 0 && tab ? (
        <Tabs
          value={tab}
          onValueChange={(next) => setSearch({ tab: next }, { replace: true })}
          className="mt-10"
        >
          <TabsList className="overflow-x-auto">
            {tabs.map((item) => (
              <TabsTrigger key={item} value={item}>
                {t(`tabs.${item}`)}
                {item === 'review' && unrestricted.data?.length ? (
                  <Count value={unrestricted.data.length} tone="accent" />
                ) : null}
              </TabsTrigger>
            ))}
          </TabsList>
          {tabs.includes('runs') ? (
            <TabsContent value="runs" className="pt-6">
              <RunsSection connection={connection} />
            </TabsContent>
          ) : null}
          {tabs.includes('deliveries') && connector ? (
            <TabsContent value="deliveries" className="pt-6">
              <DeliveriesSection connection={connection} connector={connector} />
            </TabsContent>
          ) : null}
          {tabs.includes('review') ? (
            <TabsContent value="review" className="pt-6">
              <RestrictedSection
                connection={connection}
                levels={levels}
                items={unrestricted.data ?? []}
              />
            </TabsContent>
          ) : null}
          {tabs.includes('actions') && connector ? (
            <TabsContent value="actions" className="pt-6">
              <ActionsSection connection={connection} connector={connector} />
            </TabsContent>
          ) : null}
          <TabsContent value="settings" className="pt-6">
            {connector ? (
              <SettingsSection
                connection={connection}
                connector={connector}
                projects={projects}
                levels={levels}
              />
            ) : (
              <p className="text-sm text-fg-muted">{t('detail.connectorMissing')}</p>
            )}
          </TabsContent>
        </Tabs>
      ) : null}
    </div>
  )
}

function Meta({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-0.5">
      <dt className="text-xs font-semibold text-fg-subtle">{label}</dt>
      <dd className="text-fg tabular-nums">{children}</dd>
    </div>
  )
}
