import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { ClaudeInstall } from '@/features/agents/ClaudeInstall'
import type { ClaudeOptions } from '@/features/agents/ClaudeInstall'
import { Segments } from '@/features/people/Segments'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { Fold } from './Fold'
import { useWhere } from './reach'
import { Step, Steps } from './Steps'

type Hook = ClaudeOptions['hooks'][number]
const HOOKS: Hook[] = ['context', 'skills', 'save', 'diary', 'tasks']
const writesToProject = (hook: Hook) => hook !== 'context' && hook !== 'skills'
const canWrite = (role: string) => ['editor', 'admin', 'owner'].includes(role)
const tall = 'max-[760px]:[&_select]:h-11'

/** Claude Code: where it works and what it does by itself, then one command for the terminal. */
export function ClaudeCodeSteps({
  workspaceId: startWorkspace,
  binding,
  mcp,
}: {
  workspaceId: string
  /** The installation being changed, whose choices are the start. */
  binding?: Schemas['BindingOut']
  /** Claude Code reaches the tools only over https; what it does by itself works anyway. */
  mcp: boolean
}) {
  const { t } = useTranslation('settings')
  const { t: agents } = useTranslation('agents')
  const { t: common } = useTranslation()
  const label = useWorkspaceLabel()
  const where = useWhere()
  const workspaces = useWorkspaces().filter((workspace) => workspace.role !== 'guest')
  const [workspaceId, setWorkspaceId] = useState(binding?.workspace_id ?? startWorkspace)
  const [projectId, setProjectId] = useState(binding?.project_id)
  const [rank, setRank] = useState(binding?.level_rank)
  const [scope, setScope] = useState<ClaudeOptions['scope']>(binding?.scope ?? 'repository')
  const [hooks, setHooks] = useState<Hook[]>(binding?.hooks ?? ['context', 'save', 'diary'])
  const [channel, setChannel] = useState(binding?.channel_id ?? '')

  const writes = hooks.some(writesToProject)
  const workspace = workspaces.find((item) => item.id === workspaceId) ?? workspaces[0]
  const projects = useProjects(workspace?.id)
  const levels = useLevels(workspace?.id)
  const choices = projects.data?.filter((item) => !writes || canWrite(item.role)) ?? []
  const project = projectId ? choices.find((item) => item.id === projectId) : choices[0]
  const allowed = (levels.data ?? [])
    .filter((item) => item.rank <= (workspace?.clearance_rank ?? -1))
    .sort((a, b) => a.rank - b.rank)
  const level =
    allowed.find((item) => item.rank === rank) ??
    allowed.find((item) => item.rank === project?.default_level_rank) ??
    allowed[0]
  const tasks = hooks.includes('tasks')
  const channels = useQuery({
    queryKey: ['claude-code', 'channels', project?.id, level?.rank],
    enabled: tasks && Boolean(project && level),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/mcp/claude-code/channels', {
          params: { query: { project_id: project!.id, level_rank: level!.rank } },
        }),
      ),
  })
  const channelId = tasks && channels.data?.some((item) => item.id === channel) ? channel : null
  // The command waits until the channel is known to be still a good one.
  const checking = tasks && Boolean(channel) && channels.isPending
  const options: ClaudeOptions | undefined =
    project && level && !checking
      ? { project_id: project.id, level_rank: level.rank, scope, hooks, channel_id: channelId }
      : undefined
  const failed = [projects, levels].find((query) => query.isError)

  function toggle(hook: Hook, on: boolean) {
    setHooks((current) => HOOKS.filter((item) => (item === hook ? on : current.includes(item))))
    if (hook === 'tasks' && !on) setChannel('')
  }

  return (
    <Steps>
      <Step number={1} title={t('youApps.code.where')}>
        <div className="grid gap-3">
          <Segments
            label={t('youApps.code.where')}
            value={scope}
            onChoose={setScope}
            options={[
              { value: 'repository', label: t('youApps.code.repository') },
              { value: 'global', label: t('youApps.code.global') },
            ]}
          />
          <div className="grid gap-3 min-[561px]:grid-cols-2">
            {workspaces.length > 1 ? (
              <FormField label={t('youApps.code.workspace')}>
                <Select
                  className={tall}
                  value={workspace?.id ?? ''}
                  onChange={(event) => {
                    setWorkspaceId(event.target.value)
                    setProjectId(undefined)
                    setRank(undefined)
                    setChannel('')
                  }}
                >
                  {workspaces.map((item) => (
                    <option key={item.id} value={item.id}>
                      {label(item)}
                    </option>
                  ))}
                </Select>
              </FormField>
            ) : null}
            <FormField label={t('youApps.code.project')}>
              <Select
                className={tall}
                value={project?.id ?? ''}
                disabled={!choices.length}
                onChange={(event) => {
                  setProjectId(event.target.value)
                  setRank(undefined)
                  setChannel('')
                }}
              >
                {!project ? <option value="">{agents('claude.chooseProject')}</option> : null}
                {choices.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </FormField>
            {allowed.length > 1 ? (
              <FormField label={t('youApps.code.levelLabel')}>
                <Select
                  className={tall}
                  value={level?.rank ?? ''}
                  onChange={(event) => {
                    setRank(Number(event.target.value))
                    setChannel('')
                  }}
                >
                  {allowed.map((item) => (
                    <option key={item.rank} value={item.rank}>
                      {levelName(item, common)}
                    </option>
                  ))}
                </Select>
              </FormField>
            ) : null}
          </div>
          {failed ? (
            <LoadError
              error={failed.error}
              onRetry={() => void failed.refetch()}
              className="p-0 sm:p-0"
            />
          ) : projects.isSuccess && !choices.length ? (
            <p className="text-sm">{agents('claude.emptyProjects')}</p>
          ) : null}
          <Fold label={t('youApps.code.advanced')} hint={t('youApps.code.advancedWhat')}>
            <div role="group" aria-label={t('youApps.code.advancedWhat')} className="grid gap-2.5">
              {HOOKS.map((hook) => (
                <div key={hook}>
                  <Checkbox
                    className="max-[760px]:min-h-11"
                    aria-describedby={`claude-hook-${hook}`}
                    label={t(`youApps.code.hooks.${hook}`)}
                    checked={hooks.includes(hook)}
                    onCheckedChange={(checked) => toggle(hook, checked === true)}
                  />
                  <p id={`claude-hook-${hook}`} className="ml-6 text-sm">
                    {agents(`claude.hook.${hook}.sends`)}
                  </p>
                </div>
              ))}
              {tasks ? (
                <div className="ml-6 grid gap-1.5">
                  <FormField label={t('youApps.code.channel')} help={agents('claude.channelHelp')}>
                    <Select
                      className={tall}
                      value={channelId ?? ''}
                      onChange={(event) => setChannel(event.target.value)}
                    >
                      <option value="">{t('youApps.code.noChannel')}</option>
                      {channels.data?.map((item) => (
                        <option key={item.id} value={item.id}>
                          #{item.name}
                        </option>
                      ))}
                    </Select>
                  </FormField>
                  {channels.isError ? (
                    <LoadError
                      error={channels.error}
                      onRetry={() => void channels.refetch()}
                      className="p-0 sm:p-0"
                    />
                  ) : null}
                </div>
              ) : null}
            </div>
          </Fold>
        </div>
      </Step>
      <Step number={2} title={t('youApps.code.paste')}>
        {binding ? <p className="text-sm">{agents('claude.changeHelp')}</p> : null}
        <ClaudeInstall
          options={options}
          tokenSummary={
            workspace && project && level
              ? `${t(writes ? 'youApps.reach.write' : 'youApps.reach.read', {
                  where: where({
                    workspace,
                    projects: [project.name],
                    level: allowed.length > 1 ? levelName(level, common) : undefined,
                  }),
                })}.`
              : undefined
          }
        />
        {mcp ? null : <p className="text-sm">{agents('claude.mcpRequiresHttps')}</p>}
      </Step>
      <Step number={3} title={t('youApps.code.approve')}>
        <p className="text-sm">{t('youApps.code.approveHow')}</p>
      </Step>
    </Steps>
  )
}
