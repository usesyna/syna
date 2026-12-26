import { Lock, Radio, Zap } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { LoadError } from '@/components/LoadError'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconXs } from '@/components/ui/icon'
import { SearchField } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useShortcuts } from '@/features/memories/keys'
import { WhoMay } from '@/features/settings/WhoMay'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { hasCapability, useConnectors } from './api'
import type { Connector } from './api'
import { creatableScopes } from './access'
import {
  ConnectorGlyph,
  SourcesFrame,
  gutter,
  useConnectorDescription,
  useConnectorName,
} from './parts'
import { sourcePaths } from './paths'
import { useSourceTarget, useSourcesCrumbs } from './scope'

export function CatalogPage() {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const project = useSourceTarget()
  usePageTitle(...useSourcesCrumbs(), t('catalogue.title'))
  if (creatableScopes(workspace).length === 0) {
    return (
      <SourcesFrame title={t('catalogue.title')}>
        <div className={gutter}>
          <EmptyState
            icon={Lock}
            titleAs="h2"
            title={t('catalogue.noAccessTitle')}
            description={
              <WhoMay workspace={workspace} action="personal_sources" className="text-fg-muted" />
            }
          />
        </div>
      </SourcesFrame>
    )
  }
  return (
    <SourcesFrame
      title={t('catalogue.title')}
      lead={project ? t('catalogue.leadProject', { name: project.name }) : t('catalogue.lead')}
    >
      <div className={gutter}>
        <Catalogue />
      </div>
    </SourcesFrame>
  )
}

/** The installed connectors, searchable, each leading to its guided setup. */
export function Catalogue({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const project = useSourceTarget()?.slug
  const navigate = useNavigate()
  // From the sources of the instance: the setup starts with "Whole instance" chosen.
  const [params] = useSearchParams()
  const scope = params.get('scope') === 'instance' ? '?scope=instance' : ''
  const connectors = useConnectors()
  const name = useConnectorName()
  const describe = useConnectorDescription()
  const [query, setQuery] = useState('')
  const search = useRef<HTMLInputElement>(null)
  useShortcuts({ '/': () => search.current?.focus() })

  if (connectors.isPending) {
    return (
      <div aria-busy className="grid gap-x-2 gap-y-1 sm:grid-cols-2">
        {[0, 1, 2, 3].map((index) => (
          <div key={index} className="flex gap-3 px-0 py-2.5">
            <Skeleton className="size-8 rounded-sm" />
            <div className="grid flex-1 gap-2.5 pt-1">
              <Skeleton className="w-1/3" />
              <Skeleton className="w-5/6" />
            </div>
          </div>
        ))}
      </div>
    )
  }
  if (connectors.isError) {
    return (
      <LoadError error={connectors.error} onRetry={connectors.refetch} className="p-0 sm:p-0" />
    )
  }

  const needle = query.trim().toLowerCase()
  const shown = connectors.data.filter((connector) =>
    [connector.key, name(connector.key, connector.name), describe(connector), connector.description]
      .join(' ')
      .toLowerCase()
      .includes(needle),
  )

  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {compact ? (
          <h2 className="font-display text-lg font-semibold tracking-heading">
            {t('catalogue.pick')}
          </h2>
        ) : null}
        <SearchField
          ref={search}
          label={t('catalogue.search')}
          placeholder={t('catalogue.search')}
          value={query}
          onValueChange={setQuery}
          shortcut="/"
          className="w-full sm:w-72"
          onKeyDown={(event) => {
            if (event.key === 'Enter' && shown.length === 1) {
              void navigate(`${sourcePaths.setup(workspace.slug, shown[0]!.key, project)}${scope}`)
            }
          }}
        />
      </div>
      {shown.length === 0 ? (
        <p className="py-6 text-sm text-fg-subtle">{t('catalogue.noMatch', { query })}</p>
      ) : (
        <ul className="-mx-3 grid gap-x-2 gap-y-1 sm:grid-cols-2">
          {shown.map((connector) => (
            <ConnectorCard
              key={connector.key}
              connector={connector}
              project={project}
              scope={scope}
            />
          ))}
        </ul>
      )}
    </div>
  )
}

function ConnectorCard({
  connector,
  project,
  scope = '',
}: {
  connector: Connector
  project?: string
  scope?: string
}) {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const name = useConnectorName()(connector.key, connector.name)
  const description = useConnectorDescription()(connector)
  const imports = t(`connectors.${connector.key}.imports`, { defaultValue: '' })
  return (
    <li>
      <Link
        to={`${sourcePaths.setup(workspace.slug, connector.key, project)}${scope}`}
        className="group/card flex h-full gap-3 rounded-md px-3 py-2.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
      >
        <ConnectorGlyph connector={connector.key} className="mt-0.5" />
        <span className="grid min-w-0 flex-1 content-start gap-0.5">
          <span className="font-semibold text-fg">{name}</span>
          <span className="text-sm leading-snug text-fg-muted">{description}</span>
          {imports ? (
            <span className="text-xs leading-snug text-fg-subtle">
              {t('catalogue.imports', { what: imports })}
            </span>
          ) : null}
          <span className="mt-0.5 flex flex-wrap gap-x-3 gap-y-1 text-xs text-fg-subtle empty:hidden">
            {hasCapability(connector, 'webhook') ? (
              <span className="inline-flex items-center gap-1">
                <Radio aria-hidden className={iconXs} />
                {hasCapability(connector, 'pull')
                  ? t('catalogue.realtime')
                  : t('catalogue.pushOnly')}
              </span>
            ) : null}
            {hasCapability(connector, 'actions') ? (
              <span className="inline-flex items-center gap-1">
                <Zap aria-hidden className={iconXs} />
                {t('catalogue.actions')}
              </span>
            ) : null}
          </span>
        </span>
      </Link>
    </li>
  )
}
