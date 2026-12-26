import { ChevronLeft, Play, Square } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { Switch } from '@/components/ui/Checkbox'
import { AuthorAvatar, AuthorTag } from '@/features/conversations/message/author'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import {
  isActive,
  useAgent,
  useAgentActions,
  useAgentRuns,
  useAgents,
} from '@/features/workspaceAgents/api'
import type { AgentDetail } from '@/features/workspaceAgents/api'
import { toggleAbility } from '@/features/workspaceAgents/setup'
import { settingsPaths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { OwnLine, Section } from '../../lines/Line'
import { SettingsPage } from '../../lines/SettingsPage'
import { Ask, touch } from '../pieces'
import {
  AbilitiesLine,
  ActionsLine,
  BudgetLine,
  CostsLine,
  InstructionsLine,
  LevelLine,
  ModelLine,
  ReadsLine,
  SponsorLine,
  WhoLine,
  WritesLine,
  useSaveAgent,
} from './SetupLines'
import { EventLine, MentionLine, ScheduleLine } from './StartLines'
import { Runs } from './Runs'

const RUNS_SHOWN = 20

/** One agent: what it is, what it may do, when it starts and what it did. */
export function AgentPage({ agentId }: { agentId: string }) {
  const { t } = useTranslation('workspaceAgents')
  const workspace = useCurrentWorkspace()
  const agent = useAgent(agentId)
  const found = agent.data
  return (
    <SettingsPage
      page="ws.agents"
      above={
        <Link
          to={settingsPaths.workspace(workspace.slug, 'agents')}
          className="mb-3 inline-flex h-8 items-center gap-1 rounded-sm pr-2 text-sm font-medium text-fg-muted hover:text-fg max-[760px]:h-11"
        >
          <ChevronLeft aria-hidden className="size-4" />
          {t('page.back')}
        </Link>
      }
      title={
        found ? (
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <AuthorAvatar
              size="xl"
              author={{ kind: 'bot', name: found.name, icon: found.avatar, userId: found.user_id }}
            />
            <span className="min-w-0 wrap-anywhere">{found.name}</span>
            <AuthorTag author={{ kind: 'bot', agent: true }} />
          </span>
        ) : undefined
      }
      sentence={found?.description || t('list.lead')}
      actions={found?.setup || found?.costs ? <Controls agent={found} /> : undefined}
    >
      {agent.isError ? (
        <LoadError error={agent.error} onRetry={() => void agent.refetch()} />
      ) : found ? (
        <Body agent={found} />
      ) : (
        <ListLoading rows={6} />
      )}
    </SettingsPage>
  )
}

/** On or off, and a run by hand; while it works, the way to stop it. */
function Controls({ agent }: { agent: AgentDetail }) {
  const { t } = useTranslation('workspaceAgents')
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const { turn, start, stop } = useAgentActions(workspace.id)
  const unavailable = agent.unavailable
  const running = useAgentRuns(agent.id, RUNS_SHOWN).data?.runs.filter(isActive) ?? []
  const [busy, setBusy] = useState(false)

  async function attempt(step: () => Promise<unknown>) {
    setBusy(true)
    try {
      await step()
    } catch (error) {
      notify({ tone: 'error', title: errorMessage(error) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex shrink-0 items-center gap-3">
      <Switch
        className="min-h-8 max-[760px]:min-h-11"
        label={t(agent.enabled ? 'page.on' : 'page.off')}
        checked={agent.enabled}
        // Turning it off always works; who only looks after what it costs does no more than that.
        disabled={busy || (!agent.enabled && (!agent.setup || Boolean(unavailable)))}
        onCheckedChange={(on) => void attempt(() => turn(agent.id, on))}
      />
      {running.length ? (
        <Button
          className={touch}
          disabled={busy}
          onClick={() => void attempt(() => Promise.all(running.map((run) => stop(run))))}
        >
          <Square aria-hidden />
          {t('page.stop')}
        </Button>
      ) : !agent.setup ? null : (
        <Button
          className={touch}
          disabled={busy || !agent.enabled || Boolean(unavailable)}
          onClick={() => void attempt(() => start(agent.id))}
        >
          <Play aria-hidden />
          {t('page.start')}
        </Button>
      )}
    </div>
  )
}

function Body({ agent }: { agent: AgentDetail }) {
  const { t } = useTranslation('workspaceAgents')
  const none = useAgents(useCurrentWorkspace().id).data?.unavailable
  if (!agent.setup)
    return (
      <>
        {agent.costs ? (
          <Section title={t('page.limits')}>
            <CostsLine agent={agent} costs={agent.costs} />
          </Section>
        ) : null}
        <Runs agent={agent} />
      </>
    )
  return (
    <>
      {none ? (
        <Callout className="mb-7">{t(`unavailable.${none}`)}</Callout>
      ) : agent.unavailable ? (
        <Callout tone="warning" className="mb-7">
          {t(`page.unavailable.${agent.unavailable}`)}
        </Callout>
      ) : agent.pause_reason ? (
        <Callout tone="warning" className="mb-7">
          {t(`pause.${agent.pause_reason}`)}
        </Callout>
      ) : agent.enabled && !agent.setup.schedule && !agent.setup.event && !agent.on_mention ? (
        <NeverStarts agent={agent} />
      ) : null}
      <Section>
        <WhoLine agent={agent} setup={agent.setup} />
        <InstructionsLine agent={agent} setup={agent.setup} />
      </Section>
      <Section title={t('page.reach')}>
        <ReadsLine agent={agent} setup={agent.setup} />
        <WritesLine agent={agent} setup={agent.setup} />
        <LevelLine agent={agent} setup={agent.setup} />
        <AbilitiesLine agent={agent} setup={agent.setup} />
        <SponsorLine agent={agent} setup={agent.setup} />
      </Section>
      <Section title={t('page.starts')}>
        <ScheduleLine agent={agent} setup={agent.setup} />
        <EventLine agent={agent} setup={agent.setup} />
        <MentionLine agent={agent} setup={agent.setup} />
      </Section>
      <Section title={t('page.limits')}>
        <ModelLine agent={agent} setup={agent.setup} />
        <BudgetLine agent={agent} setup={agent.setup} />
        <ActionsLine agent={agent} setup={agent.setup} />
      </Section>
      <Runs agent={agent} />
      <Section>
        <RemoveLine agent={agent} />
      </Section>
    </>
  )
}

/** On, but with nothing that starts it: the quickest way to make it useful is to let it answer. */
function NeverStarts({ agent }: { agent: AgentDetail }) {
  const { t } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.mention', agent)
  const abilities = toggleAbility(agent.setup!.abilities, 'conversations', true)
  return (
    <Callout tone="warning" className="mb-7">
      {t('idle.text')}{' '}
      <button
        type="button"
        className="font-semibold underline underline-offset-2"
        disabled={saving}
        onClick={() => save({ on_mention: true, abilities })}
      >
        {t('idle.answer')}
      </button>
    </Callout>
  )
}

function RemoveLine({ agent }: { agent: AgentDetail }) {
  const { t } = useTranslation('workspaceAgents')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const { remove } = useAgentActions(workspace.id)
  const [asking, setAsking] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [error, setError] = useState<unknown>(null)

  async function confirm() {
    setRemoving(true)
    try {
      await remove(agent.id)
      void navigate(settingsPaths.workspace(workspace.slug, 'agents'), { replace: true })
    } catch (problem) {
      setError(problem)
      setRemoving(false)
    }
  }

  return (
    <>
      <OwnLine
        id="agent.remove"
        name={t('remove.name')}
        value={<span className="font-regular text-fg-muted">{t('remove.value')}</span>}
        end={
          <Button size="sm" variant="destructive" className={touch} onClick={() => setAsking(true)}>
            {t('remove.button')}
          </Button>
        }
      />
      <Ask
        open={asking}
        onOpenChange={setAsking}
        title={t('remove.title', { name: agent.name })}
        confirmLabel={t('remove.button')}
        destructive
        pending={removing}
        error={error}
        onConfirm={() => void confirm()}
      >
        <p>{t('remove.body')}</p>
      </Ask>
    </>
  )
}
