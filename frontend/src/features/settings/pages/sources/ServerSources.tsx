import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { useInstanceConnections, useRoutingRules } from '@/features/sources/api'
import type { Connection } from '@/features/sources/api'
import { ConnectionActions } from '@/features/sources/ConnectionActions'
import { healthKind, sortConnections } from '@/features/sources/health'
import {
  ConnectorGlyph,
  ProblemNote,
  useConnectorName,
  useHealthSentence,
  useNow,
} from '@/features/sources/parts'
import { RuleSentence } from '@/features/sources/Routing'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { formatRelative } from '@/lib/format'
import { Help } from '../../lines/controls'
import { LineList, Thing } from '../../lines/Line'
import { LineFailed, touch } from '../pieces'
import { useSourceHome } from './useSourceHome'

/** The sources of the whole server, one line each. */
export function ServerSources() {
  const { t } = useTranslation('settings')
  const connections = useInstanceConnections(true)
  if (connections.isError) return <LineFailed id="server.sources" query={connections} />
  const list = connections.data
  return (
    <LineList
      id="server.sources"
      value={
        list &&
        (list.length
          ? t('serverSources.sources.count', { count: list.length })
          : t('serverSources.sources.noneShort'))
      }
    >
      {!list ? (
        <Skeleton className="my-3 h-6" />
      ) : list.length ? (
        sortConnections(list).map((connection) => (
          <Source key={connection.id} connection={connection} />
        ))
      ) : (
        <p className="border-t border-border py-3 text-fg-muted">
          {t('serverSources.sources.none')}
        </p>
      )}
    </LineList>
  )
}

function useStateText() {
  const { t, i18n } = useTranslation('settings')
  return (connection: Connection, now: number): string => {
    const kind = healthKind(connection)
    const last = connection.health.last_success_at
    const when = last && formatRelative(last, i18n.language, now)
    if (kind === 'ok') return t('serverSources.state.ok', { when })
    // The server says when it last went well, not when it began to fail.
    if ((kind === 'failing' || kind === 'stopped') && when)
      return t(`serverSources.state.${kind}Since`, { when })
    return t(`serverSources.state.${kind}`)
  }
}

function Source({ connection }: { connection: Connection }) {
  const connectorName = useConnectorName()
  const stateText = useStateText()
  const now = useNow()
  const kind = healthKind(connection)
  const name = connectorName(connection.connector, connection.connector_name)
  const text = stateText(connection, now)
  const wrong = kind === 'stopped' || kind === 'failing'
  return (
    <Thing
      id={`source:${connection.id}`}
      name={name}
      icon={<ConnectorGlyph connector={connection.connector} className="size-6" />}
      value={
        <>
          {connection.name === name ? null : `${connection.name}, `}
          <span className={wrong ? 'text-danger-text' : 'text-fg-muted'}>{text}</span>
        </>
      }
    >
      <SourceDetails connection={connection} />
    </Thing>
  )
}

function SourceDetails({ connection }: { connection: Connection }) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const sentence = useHealthSentence()
  const { fallback, href } = useSourceHome()(connection, 'routing')
  const draft = connection.state === 'draft'
  const rules = useRoutingRules(connection.id, !draft)
  const { problem } = connection.health
  return (
    <div className="grid gap-3">
      {healthKind(connection) === 'ok' ? null : <Help>{sentence(connection)}</Help>}
      {problem ? <ProblemNote problem={problem} /> : null}
      {draft ? null : rules.isError ? (
        <LoadError
          error={rules.error}
          onRetry={() => void rules.refetch()}
          className="p-0 sm:p-0"
        />
      ) : rules.isPending ? (
        <Skeleton className="h-10" />
      ) : (
        <div className="grid gap-2">
          {rules.data.length ? (
            <ol
              aria-label={t('serverSources.sources.rules', { count: rules.data.length })}
              className="grid list-decimal gap-1.5 pl-5 marker:text-sm marker:text-fg-subtle"
            >
              {rules.data.map((rule) => (
                <li key={rule.id}>
                  <RuleSentence rule={rule} />
                </li>
              ))}
            </ol>
          ) : (
            <Help>{t('serverSources.sources.noRules')}</Help>
          )}
          <Help>
            {fallback
              ? t('serverSources.sources.rest', { workspace: label(fallback) })
              : t('serverSources.sources.restHidden')}
          </Help>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {href ? (
          <Button asChild size="sm" className={touch}>
            <Link to={href}>
              {t(draft ? 'serverSources.sources.finish' : 'serverSources.sources.changeRules')}
            </Link>
          </Button>
        ) : null}
        {draft ? null : (
          <ConnectionActions
            connection={connection}
            showSync
            primaryClassName={touch}
            menuClassName="max-[760px]:size-11"
          />
        )}
      </div>
    </div>
  )
}
