import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Markdown } from '@/features/memories/Markdown'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { isActive, useAgentRun, useAgentRuns, useUndoChange } from '@/features/workspaceAgents/api'
import type {
  AgentDetail,
  AgentRun,
  AgentRunDetail,
  AgentTarget,
} from '@/features/workspaceAgents/api'
import { linkedAnswer } from '@/features/workspaceAgents/setup'
import { formatCost, formatDateTime } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { OwnLine, Section } from '../../lines/Line'
import { Item, Items, touch } from '../pieces'
import { runState } from './words'

const STEP = 20
/** The most the server gives at once. */
const MOST = 100

/** What the agent did, the latest first, for who may read what it read. */
export function Runs({ agent }: { agent: AgentDetail }) {
  const { t, i18n } = useTranslation('workspaceAgents')
  const [limit, setLimit] = useState(STEP)
  const runs = useAgentRuns(agent.id, limit)
  return (
    <Section title={t('runs.title')}>
      {runs.isError ? (
        <LoadError error={runs.error} onRetry={() => void runs.refetch()} />
      ) : !runs.data ? (
        <ListLoading rows={3} />
      ) : runs.data.runs.length ? (
        <>
          {runs.data.runs.map((run) => (
            <OwnLine
              key={run.id}
              id={`run:${run.id}`}
              full
              name={formatDateTime(run.started_at ?? run.created_at, i18n.language)}
              value={<RunValue run={run} />}
              why={
                run.restricted
                  ? t(run.restricted_because === 'gone' ? 'runs.gone' : 'runs.restricted')
                  : run.unverified
                    ? t('runs.unverified', { count: run.unverified })
                    : undefined
              }
            >
              {run.restricted ? undefined : <RunBody run={run} />}
            </OwnLine>
          ))}
          {runs.data.has_more && limit < MOST ? (
            <Button
              className={`mt-3 ${touch}`}
              loading={runs.isPlaceholderData}
              onClick={() => setLimit((now) => Math.min(MOST, now + STEP))}
            >
              {t('runs.more')}
            </Button>
          ) : null}
        </>
      ) : (
        <p className="text-fg-muted">{t('runs.none')}</p>
      )}
    </Section>
  )
}

function RunValue({ run }: { run: AgentRun }) {
  const { t, i18n } = useTranslation('workspaceAgents')
  return (
    <>
      {runState(run, t)}
      <span className="font-regular text-fg-muted">
        {run.actions ? `, ${t('runs.changes', { count: run.actions })}` : ''}
        {run.cost_usd && Number(run.cost_usd)
          ? `, ${formatCost(Number(run.cost_usd), i18n.language)}`
          : ''}
      </span>
    </>
  )
}

function targetHref(target: AgentTarget, workspace: string): string | null {
  if (target.page_id)
    return target.kind === 'whiteboard'
      ? `/whiteboards/${target.page_id}`
      : `/pages/${target.page_id}`
  if (target.conversation_id) return paths.conversation(workspace, target.conversation_id)
  return target.kind === 'project' ? null : paths.memory(workspace, target.id)
}

function Target({ target }: { target: AgentTarget | null | undefined }) {
  const { t } = useTranslation('workspaceAgents')
  const workspace = useCurrentWorkspace()
  if (!target) return <>{t('run.gone')}</>
  const title = target.title || t('event.unnamed')
  const href = targetHref(target, workspace.slug)
  return href ? (
    <Link
      to={href}
      className="font-medium text-secondary-text underline decoration-secondary-text/40 underline-offset-2 hover:decoration-secondary-text"
    >
      {title}
    </Link>
  ) : (
    <>{title}</>
  )
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="grid gap-1">
      <h3 className="text-sm font-[650]">{title}</h3>
      {children}
    </div>
  )
}

function RunBody({ run }: { run: AgentRun }) {
  const detail = useAgentRun(run.id, isActive(run))
  if (detail.isError)
    return <LoadError error={detail.error} onRetry={() => void detail.refetch()} />
  return detail.data ? <RunParts run={detail.data} /> : <ListLoading rows={3} />
}

function RunParts({ run }: { run: AgentRunDetail }) {
  const { t } = useTranslation('workspaceAgents')
  const workspace = useCurrentWorkspace()
  const sources = new Map(
    (run.sources ?? []).flatMap((source) => {
      const href = targetHref(source, workspace.slug)
      return href ? [[source.number, href] as const] : []
    }),
  )
  const read = run.read ?? []
  const changes = run.changes ?? []
  const verification = run.verification
  const refused = (run.steps ?? []).filter(
    (step) => step.outcome !== 'ok' && TOOLS.some((tool) => tool === step.tool),
  ).length
  return (
    <div className="grid max-w-(--measure) gap-5">
      <p>
        {t(`run.trigger.${run.trigger}`, { name: run.asked_by?.name ?? t('run.someone') })}
        {run.started_from ? (
          <>
            {': '}
            <Target target={run.started_from} />
          </>
        ) : null}
      </p>
      {run.answer ? (
        <Part title={t('run.answer')}>
          <Markdown>{linkedAnswer(run.answer, sources)}</Markdown>
        </Part>
      ) : null}
      {verification ? (
        <Part title={t('run.check')}>
          {!verification.done || typeof verification.follows_instructions !== 'boolean' ? (
            <p>{t('run.notChecked')}</p>
          ) : (
            <>
              <p>
                {t(verification.follows_instructions ? 'run.followed' : 'run.strayed')}{' '}
                {verification.unverified?.length ? t('run.unverified') : t('run.verified')}
              </p>
              {verification.unverified?.length ? (
                <ul className="list-disc pl-5 text-fg-muted">
                  {verification.unverified.map((line, index) => (
                    <li key={index} className="wrap-anywhere">
                      {line}
                    </li>
                  ))}
                </ul>
              ) : null}
            </>
          )}
        </Part>
      ) : null}
      {changes.length ? (
        <Part title={t('run.changes')}>
          <Items label={t('run.changes')}>
            {changes.map((change) => (
              <Change key={change.index} run={run} change={change} />
            ))}
          </Items>
          {run.conversation_id ? (
            <Link
              to={`${paths.ask(workspace.slug)}/${run.conversation_id}`}
              className="justify-self-start font-medium text-secondary-text hover:underline"
            >
              {t('run.proposals')}
            </Link>
          ) : null}
        </Part>
      ) : null}
      {refused ? <p>{t('run.refused', { count: refused })}</p> : null}
      {read.length ? (
        <Part title={t('run.read')}>
          <ul className="flex flex-wrap gap-x-4 gap-y-1">
            {read.map((target) => (
              <li key={target.id} className="min-w-0 wrap-anywhere">
                <Target target={target} />
              </li>
            ))}
          </ul>
          {(run.read_total ?? 0) > read.length ? (
            <Help>{t('run.readMore', { count: run.read_total! - read.length })}</Help>
          ) : null}
        </Part>
      ) : null}
      {run.model ? <Help>{t('run.model', { model: run.model })}</Help> : null}
    </div>
  )
}

const TOOLS = [
  'create_page',
  'update_page',
  'create_rows',
  'update_row',
  'post_message',
  'reply_to_comment_thread',
] as const

function Change({
  run,
  change,
}: {
  run: AgentRunDetail
  change: NonNullable<AgentRunDetail['changes']>[number]
}) {
  const { t, i18n } = useTranslation('workspaceAgents')
  const notify = useToast()
  const undo = useUndoChange(run.id)
  const tool = TOOLS.find((item) => item === change.tool) ?? 'update_page'
  return (
    <Item
      title={<Target target={change.target} />}
      sub={[
        t(`run.tool.${tool}`, { count: change.count ?? 1 }),
        change.proposed ? t('run.proposed') : null,
        change.undone_at
          ? t('run.undone', { when: formatDateTime(change.undone_at, i18n.language) })
          : null,
      ]
        .filter(Boolean)
        .join('. ')}
      end={
        change.can_undo && !isActive(run) ? (
          <Button
            size="sm"
            className={touch}
            loading={undo.isPending}
            onClick={() =>
              undo.mutate(change.index, {
                onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
              })
            }
          >
            {t('run.undo')}
          </Button>
        ) : undefined
      }
    />
  )
}
