import { Lock, Radio, Zap } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconXs } from '@/components/ui/icon'
import { SearchField } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useShortcuts } from '@/features/memories/keys'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { hasCapability, useConnectors } from './api'
import type { Connector } from './api'
import { creatableScopes } from './access'
import { ConnectorGlyph, useConnectorDescription, useConnectorName } from './parts'
import { sourcePaths } from './paths'

export function CatalogPage() {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  usePageTitle({ label: t('title'), href: paths.sources(workspace.slug) }, t('catalogue.title'))
  if (creatableScopes(workspace).length === 0) {
    return (
      <Page title={t('catalogue.title')}>
        <EmptyState
          icon={Lock}
          titleAs="h2"
          title={t('catalogue.noAccessTitle')}
          description={t('catalogue.noAccessBody')}
        />
      </Page>
    )
  }
  return (
    <Page title={t('catalogue.title')} lead={t('catalogue.lead')}>
      <Catalogue />
    </Page>
  )
}

/** The installed connectors, searchable, each leading to its guided setup. */
export function Catalogue({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const connectors = useConnectors()
  const name = useConnectorName()
  const describe = useConnectorDescription()
  const [query, setQuery] = useState('')
  const search = useRef<HTMLInputElement>(null)
  useShortcuts({ '/': () => search.current?.focus() })

  if (connectors.isPending) {
    return (
      <div aria-busy className="grid gap-3 sm:grid-cols-2">
        {[0, 1, 2, 3].map((index) => (
          <div key={index} className="flex gap-3 rounded-md border border-border p-4">
            <Skeleton className="size-10 rounded-sm" />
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
    <div className="grid gap-4">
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
          className={compact ? 'w-full sm:w-64' : 'w-full sm:w-80'}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && shown.length === 1) {
              void navigate(sourcePaths.setup(workspace.slug, shown[0]!.key))
            }
          }}
        />
      </div>
      {shown.length === 0 ? (
        <p className="py-6 text-sm text-fg-subtle">{t('catalogue.noMatch', { query })}</p>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2">
          {shown.map((connector) => (
            <ConnectorCard key={connector.key} connector={connector} />
          ))}
        </ul>
      )}
    </div>
  )
}

function ConnectorCard({ connector }: { connector: Connector }) {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const name = useConnectorName()(connector.key, connector.name)
  const description = useConnectorDescription()(connector)
  const imports = t(`connectors.${connector.key}.imports`, { defaultValue: '' })
  return (
    <li>
      <Link
        to={sourcePaths.setup(workspace.slug, connector.key)}
        className="group/card flex h-full gap-3 rounded-md border border-border bg-surface p-4 transition-[border-color,background-color] duration-(--duration-fast) ease-out hover:border-border-strong hover:bg-subtle"
      >
        <ConnectorGlyph connector={connector.key} size="lg" />
        <span className="grid min-w-0 flex-1 content-start gap-1">
          <span className="font-semibold text-fg">{name}</span>
          <span className="text-sm leading-snug text-fg-muted">{description}</span>
          {imports ? (
            <span className="text-xs leading-snug text-fg-subtle">
              {t('catalogue.imports', { what: imports })}
            </span>
          ) : null}
          <span className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-fg-subtle">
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
