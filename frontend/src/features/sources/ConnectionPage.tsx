import { SearchX } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation, useParams, useSearchParams } from 'react-router'
import { isApiError } from '@/api/client'
import { useLevels, useMe, useProjects } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { MoveImportsAction } from '@/features/memories/MoveImportsAction'
import { Button } from '@/components/ui/Button'
import { Count } from '@/components/ui/Badge'
import { DotSeparator } from '@/components/ui/Citation'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { useShortcuts } from '@/features/memories/keys'
import { TopBarSlot, useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import {
  hasCapability,
  useConnection,
  useConnector,
  useRoutingCounts,
  useUnrestricted,
  useUnrouted,
  useWaitingItem,
} from './api'
import type { Connection, Connector } from './api'
import { canManage } from './access'
import { CAPTURE_CONNECTOR, CaptureAddressSection } from './CaptureAddress'
import { ConnectionActions } from './ConnectionActions'
import {
  ActionsSection,
  DeliveriesSection,
  RestrictedSection,
  RunsSection,
  SettingsSection,
} from './ConnectionSections'
import { abilities, healthKind } from './health'
import { MakeInstanceSection } from './MakeInstance'
import { RulesSection, UnroutedSection } from './Routing'
import { seedOf } from './ruleClauses'
import {
  ConnectorGlyph,
  HealthDot,
  ProblemNote,
  SourcesFrame,
  TargetLine,
  gutter,
  When,
  useConnectorName,
  useHealthSentence,
  useNow,
} from './parts'
import { sourcePaths } from './paths'
import { connectionPath, useSourcesCrumbs } from './scope'
import { useConnectionOps } from './useOps'

type Tab = 'runs' | 'deliveries' | 'routing' | 'unrouted' | 'settings' | 'review' | 'actions'

/**
 * A connection, under the project it imports into (`p/<project>/sources/<id>`).
 * Reached by another address (the workspace one of older links, or a project it
 * no longer imports into) it moves to its own, keeping the tab asked for.
 */
export function ConnectionPage() {
  const { t } = useTranslation('sources')
  const { connectionId = '', project: slug } = useParams()
  const { search } = useLocation()
  const workspace = useCurrentWorkspace()
  const connection = useConnection(connectionId)
  const connector = useConnector(connection.data?.connector)
  const projects = useProjects(workspace.id)
  const own = projects.data?.find((project) => project.id === connection.data?.project_id)
  usePageTitle(...useSourcesCrumbs(own), connection.data?.name ?? t('detail.loading'))

  if (connection.isPending || (connection.isSuccess && projects.isPending)) return <DetailLoading />
  if (connection.isError) {
    if (isApiError(connection.error, 404)) {
      return (
        <div className={cn(gutter, 'pt-12')}>
          <EmptyState
            icon={SearchX}
            titleAs="h2"
            title={t('detail.notFoundTitle')}
            description={t('detail.notFoundBody')}
            actions={
              <Button asChild variant="primary">
                <Link to={sourcePaths.list(workspace.slug, slug)}>{t('done.back')}</Link>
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
        to={connectionPath(workspace.slug, connection.data, projects.data ?? [], { draft: true })}
      />
    )
  }
  if (own && own.slug !== slug) {
    return (
      <Navigate
        replace
        to={`${sourcePaths.connection(workspace.slug, connection.data.id, own.slug)}${search}`}
      />
    )
  }
  return <Detail connection={connection.data} connector={connector} />
}

function DetailLoading() {
  const { t } = useTranslation()
  return (
    <div aria-busy className={cn(gutter, 'pt-4 sm:pt-6')}>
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
  const unrouted = useUnrouted(connection.id, manage)
  const ops = useConnectionOps()
  const can = abilities(connection)
  const { health } = connection
  const kind = healthKind(connection)
  const pull = hasCapability(connection, 'pull')
  const capture = connection.connector === CAPTURE_CONNECTOR
  // Mail reaches a capture address as deliveries, like the requests of a webhook.
  const webhook = hasCapability(connection, 'webhook') || capture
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
        'routing',
        ...(unrouted.data?.length ? (['unrouted'] as const) : []),
        ...(unrestricted.data?.length ? (['review'] as const) : []),
        ...(actions ? (['actions'] as const) : []),
        'settings',
      ]
    : []
  const asked = search.get('tab') as Tab | null
  const tab = asked && tabs.includes(asked) ? asked : tabs[0]
  // "Make a rule from this": the new rule starts from an item that waits, read alone when
  // it is older than the newest listed here.
  const from = search.get('from')
  const fromItem = useWaitingItem(connection.id, from, unrouted.data)
  // Counted in full: the list shows the newest only.
  const counts = useRoutingCounts(manage)
  const waiting = counts.data
    ? counts.data.items
        .filter((row) => row.connection_id === connection.id)
        .reduce((total, row) => total + row.count, 0)
    : (unrouted.data?.length ?? 0)

  return (
    <SourcesFrame
      title={connection.name}
      leading={<ConnectorGlyph connector={connection.connector} size="lg" className="mt-1" />}
      meta={
        <>
          <span>{connectorName}</span>
          <DotSeparator />
          <TargetLine connection={connection} projects={projects} levels={levels} />
          {connection.scope === 'personal' ? (
            <>
              <DotSeparator />
              <span>{t('detail.personal')}</span>
            </>
          ) : null}
        </>
      }
    >
      {manage ? (
        <TopBarSlot slot="actions">
          <ConnectionActions connection={connection} showOpen={false} showSync size="sm" />
        </TopBarSlot>
      ) : null}
      <section aria-label={t('detail.health')} className={cn(gutter, 'grid gap-4')}>
        <p
          aria-live="polite"
          className="flex items-baseline gap-2.5 text-md leading-snug font-semibold"
        >
          <HealthDot kind={kind} className="translate-y-[-1px]" />
          {sentence(connection)}
        </p>
        <dl className="flex flex-wrap gap-x-8 gap-y-3 text-sm">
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
          {waiting ? (
            <Meta label={t('unrouted.title')}>
              <button
                type="button"
                className="font-semibold text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none"
                onClick={() => setSearch({ tab: 'unrouted' }, { replace: true })}
              >
                {formatNumber(waiting, i18n.language)}
              </button>
            </Meta>
          ) : null}
          {pull ? (
            <Meta label={t('interval.label')}>
              {t('interval.every', { count: connection.sync_interval_minutes })}
            </Meta>
          ) : null}
        </dl>
        {health.problem ? (
          <ProblemNote problem={health.problem}>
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
      {capture && manage ? (
        <div className={cn(gutter, 'mt-10')}>
          <CaptureAddressSection connection={connection} />
        </div>
      ) : null}

      {tabs.length > 0 && tab ? (
        <Tabs
          value={tab}
          onValueChange={(next) => setSearch({ tab: next }, { replace: true })}
          className={cn(gutter, 'mt-10')}
        >
          <TabsList className="overflow-x-auto">
            {tabs.map((item) => (
              <TabsTrigger key={item} value={item}>
                {t(`tabs.${item}`)}
                {item === 'review' && unrestricted.data?.length ? (
                  <Count value={unrestricted.data.length} tone="accent" />
                ) : null}
                {item === 'unrouted' && waiting ? <Count value={waiting} tone="accent" /> : null}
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
          <TabsContent value="routing" className="pt-6">
            <RulesSection
              connection={connection}
              seed={fromItem ? seedOf(fromItem) : undefined}
              onSeedUsed={() => setSearch({ tab: 'routing' }, { replace: true })}
            />
          </TabsContent>
          {tabs.includes('unrouted') ? (
            <TabsContent value="unrouted" className="pt-6">
              <UnroutedSection
                items={unrouted.data ?? []}
                lead={t('unrouted.leadConnection')}
                ruleHref={(item) => `?tab=routing&from=${item.id}`}
              />
            </TabsContent>
          ) : null}
          {tabs.includes('review') ? (
            <TabsContent value="review" className="pt-6">
              <RestrictedSection connection={connection} items={unrestricted.data ?? []} />
            </TabsContent>
          ) : null}
          {tabs.includes('actions') && connector ? (
            <TabsContent value="actions" className="pt-6">
              <ActionsSection connection={connection} connector={connector} />
            </TabsContent>
          ) : null}
          <TabsContent value="settings" className="grid gap-10 pt-6">
            <section className="max-w-(--measure)">
              <h2 className="font-display text-lg font-semibold tracking-heading">
                {t('settings.moveImports')}
              </h2>
              <p className="mt-0.5 mb-4 text-sm text-fg-muted">{t('settings.moveImportsLead')}</p>
              <MoveImportsAction
                workspaceId={connection.workspace_id}
                scope={{ connectionId: connection.id }}
                summary={t('settings.allImports', { name: connection.name })}
              />
            </section>
            <MakeInstanceSection connection={connection} />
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
    </SourcesFrame>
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
