import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useProjects } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import {
  createRoutingRule,
  fileUnrouted,
  isRoutingQuery,
  useInstanceConnections,
  useRoutingCounts,
  useRuleSuggestions,
  useUnrouted,
} from '@/features/sources/api'
import type { Connection } from '@/features/sources/api'
import { useConnectorName } from '@/features/sources/parts'
import { RuleSentence } from '@/features/sources/Routing'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useWorkspaces } from '@/api/hooks'
import { formatNumber } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Item, Items, LineFailed, touch } from '../pieces'
import { useSourceHome } from './useSourceHome'

/** What waits from one source in one workspace: only there it can be put in a project. */
interface Waiting {
  connection: Connection
  workspaceId: string
  count: number
}

/** What the sources of the server brought and no rule could place. */
export function UnsortedLine() {
  const { t, i18n } = useTranslation('settings')
  const connections = useInstanceConnections(true)
  const counts = useRoutingCounts(true)
  const connectorName = useConnectorName()
  const label = useWorkspaceLabel()
  const workspaces = useWorkspaces()
  const home = useSourceHome()
  const [sorting, setSorting] = useState<Waiting | null>(null)
  if (counts.isError) return <LineFailed id="server.unsorted" query={counts} />
  const rows: Waiting[] = (counts.data?.items ?? []).flatMap((row) => {
    const connection = connections.data?.find((item) => item.id === row.connection_id)
    return connection && row.count > 0
      ? [{ connection, workspaceId: row.workspace_id, count: row.count }]
      : []
  })
  const total = rows.reduce((sum, row) => sum + row.count, 0)
  const number = (value: number) => formatNumber(value, i18n.language)
  const ready = counts.data && (connections.data || connections.isError)
  return (
    <>
      <Line
        id="server.unsorted"
        value={
          ready &&
          (total
            ? t('serverSources.unsorted.value', { count: total, formatted: number(total) })
            : t('serverSources.unsorted.none'))
        }
      >
        {rows.length ? (
          <div className="grid gap-1">
            <Help>{t('serverSources.unsorted.why')}</Help>
            <Items>
              {rows.map((row) => {
                const workspace = workspaces.find((item) => item.id === row.workspaceId)
                const { href } = home(row.connection, 'unrouted')
                return (
                  <Item
                    key={`${row.connection.id}:${row.workspaceId}`}
                    title={row.connection.name}
                    sub={[
                      connectorName(row.connection.connector, row.connection.connector_name),
                      t('serverSources.unsorted.things', {
                        count: row.count,
                        formatted: number(row.count),
                      }),
                      workspace ? label(workspace) : null,
                    ]
                      .filter(Boolean)
                      .join(', ')}
                    end={
                      <>
                        {href ? (
                          <Button asChild size="sm" variant="ghost" className={touch}>
                            <Link to={href}>{t('serverSources.unsorted.oneByOne')}</Link>
                          </Button>
                        ) : null}
                        <Button size="sm" className={touch} onClick={() => setSorting(row)}>
                          {t('serverSources.unsorted.put')}
                        </Button>
                      </>
                    }
                  />
                )
              })}
            </Items>
          </div>
        ) : (
          <Help>{t('serverSources.unsorted.empty')}</Help>
        )}
      </Line>
      <Dialog open={sorting !== null} onOpenChange={(open) => (open ? null : setSorting(null))}>
        <DialogContent
          className="flex max-h-[calc(var(--screen)-2rem)] flex-col"
          aria-describedby={undefined}
        >
          <DialogHeader title={t('serverSources.unsorted.dialog')} />
          {sorting ? <Sort waiting={sorting} onDone={() => setSorting(null)} /> : null}
        </DialogContent>
      </Dialog>
    </>
  )
}

/** Titles said before "and 4 more". */
const MOST_TITLES = 4

function Sort({
  waiting: { connection, workspaceId },
  onDone,
}: {
  waiting: Waiting
  onDone: () => void
}) {
  const { t } = useTranslation('settings')
  const { t: tSources } = useTranslation('sources')
  const queryClient = useQueryClient()
  const notify = useToast()
  const unrouted = useUnrouted(connection.id)
  const suggestions = useRuleSuggestions(connection.id)
  const projects = useProjects(workspaceId)
  const options = (projects.data ?? []).filter((project) => isAdminRole(project.role))
  const here = unrouted.data?.filter((item) => item.workspace_id === workspaceId) ?? []
  // A private thing, or one that waits for what it belongs to, is not for a project of choice.
  const items = here.filter((item) => !item.awaiting_parent && !item.restricted)
  const left = here.length - items.length
  const [chosen, setChosen] = useState('')
  const [again, setAgain] = useState(false)
  const guess = items.find((item) => item.suggestion?.workspace_id === workspaceId)?.suggestion
  const project = options.find((item) => item.id === (chosen || guess?.project_id)) ?? options[0]
  const rule = suggestions.data?.find((item) => item.suggestion.project_id === project?.id)

  const sort = useMutation({
    mutationFn: async (projectId: string) => {
      // One at a time: what was put away stays put if a later one fails.
      for (const item of items) await fileUnrouted(item.id, projectId)
      if (again && rule)
        await createRoutingRule(connection.id, {
          conditions: rule.conditions,
          project_id: projectId,
          level_rank: rule.suggestion.level_rank,
          at_least_project_level: true,
        })
    },
    onSuccess: () => {
      notify({ title: t('serverSources.unsorted.done', { count: items.length }) })
      onDone()
    },
    onSettled: () => queryClient.invalidateQueries({ predicate: isRoutingQuery }),
  })

  const failed = unrouted.error ?? projects.error
  if (failed)
    return (
      <DialogBody>
        <LoadError
          error={failed}
          onRetry={() => {
            void unrouted.refetch()
            void projects.refetch()
          }}
          className="p-0 sm:p-0"
        />
      </DialogBody>
    )
  if (unrouted.isPending || projects.isPending)
    return (
      <DialogBody>
        <Skeleton className="h-28" />
      </DialogBody>
    )
  return (
    <form
      className="flex min-h-0 flex-col"
      onSubmit={(event) => {
        event.preventDefault()
        if (project) sort.mutate(project.id)
      }}
    >
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        {items.length ? (
          <ul className="grid list-disc gap-0.5 pl-5 text-sm wrap-anywhere">
            {items.slice(0, MOST_TITLES).map((item) => (
              <li key={item.id}>{item.title ?? tSources('restricted.untitled')}</li>
            ))}
            {items.length > MOST_TITLES ? (
              <li>{t('serverSources.unsorted.others', { count: items.length - MOST_TITLES })}</li>
            ) : null}
          </ul>
        ) : null}
        {left ? <Help>{t('serverSources.unsorted.left', { count: left })}</Help> : null}
        {!options.length ? (
          <Help>{t('serverSources.unsorted.noProject')}</Help>
        ) : items.length ? (
          <>
            <FormField label={t('serverSources.unsorted.project')}>
              <Select
                className="phone:[&_select]:h-11"
                value={project?.id}
                onChange={(event) => {
                  setChosen(event.target.value)
                  setAgain(false)
                }}
              >
                {options.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </FormField>
            {rule ? (
              <div className="grid gap-1">
                <Checkbox
                  checked={again}
                  onCheckedChange={(next) => setAgain(next === true)}
                  label={t('serverSources.unsorted.again')}
                />
                <div className="pl-7">
                  <RuleSentence
                    rule={{
                      conditions: rule.conditions,
                      workspace_id: rule.suggestion.workspace_id,
                      project_id: rule.suggestion.project_id,
                      level_rank: rule.suggestion.level_rank,
                      private: false,
                    }}
                  />
                </div>
              </div>
            ) : null}
          </>
        ) : null}
        {sort.isError ? <FormAlert>{errorMessage(sort.error)}</FormAlert> : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button variant="ghost" className={touch}>
            {t('page.cancel')}
          </Button>
        </DialogClose>
        <Button
          type="submit"
          variant="primary"
          className={touch}
          disabled={!project || !items.length}
          loading={sort.isPending}
        >
          {t('serverSources.unsorted.confirm')}
        </Button>
      </DialogFooter>
    </form>
  )
}
