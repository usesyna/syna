import { ChevronRight, Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { AuthorAvatar } from '@/features/conversations/message/author'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useAgents, useAgentTemplates } from '@/features/workspaceAgents/api'
import type { Agent, AgentTemplate } from '@/features/workspaceAgents/api'
import { formatCost } from '@/lib/format'
import { settingsPaths } from '@/lib/paths'
import { WhoMay } from '../../WhoMay'
import { LineList, OutsideSearch, Section } from '../../lines/Line'
import { SettingsPage } from '../../lines/SettingsPage'
import { Item, Items, LineFailed, touch } from '../pieces'
import { LimitLine } from './LimitLine'
import { NewAgentDialog } from './NewAgentDialog'
import { useAgentState } from './words'

/** The agents of the workspace, and the ready examples to start from. */
export function AgentsList() {
  const { t, i18n } = useTranslation('workspaceAgents')
  const workspace = useCurrentWorkspace()
  const agents = useAgents(workspace.id)
  const [making, setMaking] = useState<AgentTemplate | 'blank' | null>(null)
  const list = agents.data
  const creates = Boolean(list?.can_manage && !list.unavailable)
  const templates = useAgentTemplates(workspace.id, creates)
  return (
    <SettingsPage
      page="ws.agents"
      sentence={t('list.lead')}
      actions={
        creates ? (
          <Button variant="primary" className={touch} onClick={() => setMaking('blank')}>
            <Plus aria-hidden />
            {t('list.create')}
          </Button>
        ) : undefined
      }
    >
      {list?.unavailable ? (
        <OutsideSearch>
          <Callout className="mb-7">{t(`unavailable.${list.unavailable}`)}</Callout>
        </OutsideSearch>
      ) : null}
      <OutsideSearch>
        <WhoMay
          workspace={workspace}
          action="create_agents"
          className="mb-5 max-w-(--measure) text-sm text-fg-muted"
        />
      </OutsideSearch>
      {list?.yours ? (
        <OutsideSearch>
          <p className="mb-5 max-w-(--measure) text-sm text-fg-muted">
            {t('limit.yours', {
              spent: formatCost(Number(list.yours.spent_this_month_usd), i18n.language),
              budget: formatCost(Number(list.yours.monthly_budget_usd), i18n.language),
            })}
          </p>
        </OutsideSearch>
      ) : null}
      {agents.isError ? (
        <LineFailed id="ws.agents" query={agents} />
      ) : !list ? (
        <OutsideSearch>
          <ListLoading rows={3} />
        </OutsideSearch>
      ) : (
        <LineList id="ws.agents" value={t('list.count', { count: list.agents.length })}>
          <Section>
            {list.agents.length ? (
              <ul aria-label={t('list.title')}>
                {list.agents.map((agent) => (
                  <AgentRow key={agent.id} agent={agent} workspace={workspace.slug} />
                ))}
              </ul>
            ) : list.unavailable ? null : (
              <p className="text-fg-muted">{t(creates ? 'list.empty' : 'list.none')}</p>
            )}
          </Section>
        </LineList>
      )}
      <Section>
        <LimitLine />
      </Section>
      {templates.data?.length ? (
        <OutsideSearch>
          <Section title={t('list.examples')}>
            <Items label={t('list.examples')}>
              {templates.data.map((template) => (
                <Item
                  key={template.key}
                  icon={
                    <AuthorAvatar
                      size="md"
                      author={{ kind: 'bot', name: '', icon: template.avatar, userId: null }}
                    />
                  }
                  title={t(`examples.${template.key as 'late_tasks'}.name`)}
                  sub={t(`examples.${template.key as 'late_tasks'}.description`)}
                  end={
                    <Button
                      size="sm"
                      className={touch}
                      aria-label={t('list.useNamed', {
                        name: t(`examples.${template.key as 'late_tasks'}.name`),
                      })}
                      onClick={() => setMaking(template)}
                    >
                      {t('list.use')}
                    </Button>
                  }
                />
              ))}
            </Items>
          </Section>
        </OutsideSearch>
      ) : null}
      {making ? (
        <NewAgentDialog
          template={making === 'blank' ? undefined : making}
          onClose={() => setMaking(null)}
        />
      ) : null}
    </SettingsPage>
  )
}

function AgentRow({ agent, workspace }: { agent: Agent; workspace: string }) {
  const stateOf = useAgentState()
  return (
    <li className="border-t border-border last:border-b">
      <Link
        to={settingsPaths.agent(workspace, agent.id)}
        className="-mx-2.5 flex min-h-14.5 items-center gap-3 rounded-md px-2.5 py-2 outline-none hover:bg-subtle focus-visible:shadow-focus"
      >
        <AuthorAvatar
          author={{ kind: 'bot', name: agent.name, icon: agent.avatar, userId: agent.user_id }}
        />
        {/* On a phone the state goes under the name, which keeps the whole line. */}
        <span className="flex min-w-0 flex-1 flex-col leading-snug sm:flex-row sm:items-center sm:gap-3">
          <span className="grid min-w-0 flex-1">
            <span className="truncate text-md font-semibold">{agent.name}</span>
            {agent.description ? (
              <span className="truncate text-sm text-fg-muted">{agent.description}</span>
            ) : null}
          </span>
          <span className="text-sm text-fg-muted sm:max-w-[40%] sm:shrink-0 sm:text-right">
            {stateOf(agent)}
          </span>
        </span>
        <ChevronRight aria-hidden className="size-4 shrink-0 text-fg-subtle" />
      </Link>
    </li>
  )
}
