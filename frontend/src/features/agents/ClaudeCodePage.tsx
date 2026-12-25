import { useQuery } from '@tanstack/react-query'
import { CircleCheck, Download, Folder, Info, Lightbulb, Terminal } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { TwoStepConfirmProvider } from '@/features/account/confirmation'
import { useSettingsFrame } from '@/features/settings/shell/frame'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useClaudeBindings } from './api'
import type { useClientConfig } from './api'
import { ClaudeApproval } from './ClaudeApproval'
import { ClaudeInstall } from './ClaudeInstall'
import type { ClaudeOptions } from './ClaudeInstall'

type Hook = ClaudeOptions['hooks'][number]
const EVENTS: Record<Hook, string> = {
  context: 'SessionStart',
  skills: 'SessionStart',
  save: 'SessionEnd',
  diary: 'SessionEnd',
  tasks: 'Stop',
}
const HOOKS = Object.keys(EVENTS) as Hook[]
const writesToProject = (hook: Hook) => hook !== 'context' && hook !== 'skills'
const canWrite = (role: string) => ['editor', 'admin', 'owner'].includes(role)
const heading = 'font-display text-lg font-semibold tracking-heading'
const link = 'font-medium text-secondary-text underline underline-offset-2'

export function ClaudeCodePage({
  workspace,
  config,
  serverOff,
}: {
  workspace: Workspace
  config: ReturnType<typeof useClientConfig>
  serverOff: ReactNode
}) {
  const { t } = useTranslation('agents')
  const [params] = useSearchParams()
  const { hash } = useLocation()
  const navigate = useNavigate()
  const token = params.get('token')
  const bindings = useClaudeBindings(Boolean(token))
  const binding = bindings.data?.find((item) => item.token_id === token)
  const frame = useSettingsFrame()
  usePageTitle(t('claudeCode'))

  if (hash.startsWith('#approve=')) {
    return (
      <TwoStepConfirmProvider>
        <ClaudeApproval
          key={hash}
          request={hash.slice('#approve='.length)}
          onClose={() => void navigate(paths.tokens)}
        />
      </TwoStepConfirmProvider>
    )
  }

  return (
    <Page
      className="@container max-w-300"
      eyebrow={frame?.eyebrow}
      title={t('claudeCode')}
      lead={t('claude.lead')}
    >
      {config.isPending || (token && bindings.isPending) ? (
        <Skeleton className="w-1/2" />
      ) : config.isError ? (
        <LoadError error={config.error} onRetry={config.refetch} />
      ) : token && bindings.isError ? (
        <LoadError error={bindings.error} onRetry={bindings.refetch} />
      ) : config.data.enabled ? (
        <TwoStepConfirmProvider>
          <Setup
            key={binding?.token_id ?? workspace.id}
            initialWorkspace={workspace}
            binding={binding}
            mcpAvailable={config.data.url.toLowerCase().startsWith('https://')}
          />
        </TwoStepConfirmProvider>
      ) : (
        serverOff
      )}
      <SkillDownload />
    </Page>
  )
}

function Setup({
  initialWorkspace,
  binding,
  mcpAvailable,
}: {
  initialWorkspace: Workspace
  binding?: Schemas['BindingOut']
  mcpAvailable: boolean
}) {
  const { t } = useTranslation('agents')
  const { t: common } = useTranslation()
  const { t: settings } = useTranslation('settings')
  const workspaces = useWorkspaces().filter((workspace) => workspace.role !== 'guest')
  const workspaceLabel = useWorkspaceLabel()
  const [workspaceId, setWorkspaceId] = useState(binding?.workspace_id ?? initialWorkspace.id)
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
  const visibleLevels =
    levels.data?.filter((item) => item.rank <= (workspace?.clearance_rank ?? -1)) ?? []
  const level =
    visibleLevels.find((item) => item.rank === rank) ??
    visibleLevels.find((item) => item.rank === project?.default_level_rank) ??
    visibleLevels[0]
  const useTasks = hooks.includes('tasks')
  const channels = useQuery({
    queryKey: ['claude-code', 'channels', project?.id, level?.rank],
    enabled: useTasks && Boolean(project && level),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/mcp/claude-code/channels', {
          params: { query: { project_id: project!.id, level_rank: level!.rank } },
        }),
      ),
  })
  const channelId = useTasks && channels.data?.some((item) => item.id === channel) ? channel : null
  const checkingChannel = useTasks && Boolean(channel) && channels.isPending
  const options: ClaudeOptions | undefined =
    project && level && !checkingChannel
      ? { project_id: project.id, level_rank: level.rank, scope, hooks, channel_id: channelId }
      : undefined
  const error = projects.error ?? levels.error

  function toggle(hook: Hook, enabled: boolean) {
    setHooks((current) =>
      HOOKS.filter((item) => (item === hook ? enabled : current.includes(item))),
    )
    if (hook === 'tasks' && !enabled) setChannel('')
  }

  return (
    <>
      <div className="grid items-start gap-6 @4xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] @4xl:gap-8">
        <div className="grid min-w-0 gap-6">
          <section className="grid gap-3" aria-labelledby="claude-place">
            <h2 id="claude-place" className={heading}>
              {t('claude.where')}
            </h2>
            <SegmentedControl
              label={t('claude.where')}
              value={scope}
              onValueChange={setScope}
              className="w-fit flex-wrap"
              options={[
                {
                  value: 'repository',
                  label: t('claude.repository'),
                  icon: <Folder className="size-3.5" aria-hidden />,
                },
                {
                  value: 'global',
                  label: t('claude.global'),
                  icon: <Terminal className="size-3.5" aria-hidden />,
                },
              ]}
            />
            <p className="text-sm text-fg-muted">
              {t(scope === 'repository' ? 'claude.repositoryHelp' : 'claude.globalHelp')}
            </p>
            <div className="grid gap-3 @lg:grid-cols-2">
              <FormField label={t('claude.workspace')}>
                <Select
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
                      {workspaceLabel(item)}
                    </option>
                  ))}
                </Select>
              </FormField>
              <FormField label={t('claude.project')}>
                <Select
                  value={project?.id ?? ''}
                  disabled={!choices.length}
                  onChange={(event) => {
                    setProjectId(event.target.value)
                    setRank(undefined)
                    setChannel('')
                  }}
                >
                  {!project && <option value="">{t('claude.chooseProject')}</option>}
                  {choices.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </Select>
              </FormField>
              <FormField
                label={t('claude.level')}
                help={t('claude.levelHelp')}
                className="@lg:col-span-2"
              >
                <Select
                  value={level?.rank ?? ''}
                  disabled={!level}
                  onChange={(event) => {
                    setRank(Number(event.target.value))
                    setChannel('')
                  }}
                >
                  {visibleLevels.map((item) => (
                    <option key={item.rank} value={item.rank}>
                      {levelName(item, common)}
                    </option>
                  ))}
                </Select>
              </FormField>
            </div>
            {error ? (
              <LoadError
                error={error}
                onRetry={() => void (projects.error ? projects.refetch() : levels.refetch())}
              />
            ) : projects.isSuccess && !choices.length ? (
              <p className="text-sm text-fg-muted">{t('claude.emptyProjects')}</p>
            ) : null}
          </section>
          <section className="grid gap-3" aria-labelledby="claude-hooks">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3">
              <h2 id="claude-hooks" className={heading}>
                {t('claude.hooks')}
              </h2>
              <span className="text-xs text-fg-subtle">
                {hooks.length
                  ? t('claude.hookCount', { count: hooks.length })
                  : t('claude.noHooks')}
              </span>
            </div>
            <div className="grid gap-2">
              {HOOKS.map((hook) => (
                <div
                  key={hook}
                  className={cn(
                    'rounded-lg border border-border p-3',
                    hooks.includes(hook) && 'bg-subtle',
                  )}
                >
                  <Checkbox
                    checked={hooks.includes(hook)}
                    onCheckedChange={(checked) => toggle(hook, checked === true)}
                    aria-describedby={`claude-hook-${hook}`}
                    label={
                      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <span className="font-semibold">{t(`claude.hook.${hook}.title`)}</span>
                        <Badge tone={writesToProject(hook) ? 'warning' : 'info'}>
                          {t(writesToProject(hook) ? 'claude.write' : 'claude.read')}
                        </Badge>
                        <code className="text-xs text-fg-subtle">{EVENTS[hook]}</code>
                      </span>
                    }
                  />
                  <div
                    id={`claude-hook-${hook}`}
                    className="mt-1.5 ms-6 grid gap-2 text-sm text-fg-muted"
                  >
                    <p>{t(`claude.hook.${hook}.body`)}</p>
                    <p className="text-xs text-fg-subtle">{t(`claude.hook.${hook}.sends`)}</p>
                    {hook === 'tasks' && useTasks ? (
                      <FormField label={t('claude.channel')} help={t('claude.channelHelp')}>
                        <Select
                          value={channelId ?? ''}
                          onChange={(event) => setChannel(event.target.value)}
                        >
                          <option value="">{t('claude.noChannel')}</option>
                          {channels.data?.map((item) => (
                            <option key={item.id} value={item.id}>
                              # {item.name}
                            </option>
                          ))}
                        </Select>
                        {channels.error ? (
                          <LoadError error={channels.error} onRetry={channels.refetch} />
                        ) : null}
                      </FormField>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
            <p className="flex items-start gap-2 text-sm text-fg-muted">
              <Info aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
              {t('claude.changeHelp')}
            </p>
          </section>
        </div>
        <ClaudeInstall
          options={options}
          tokenSummary={
            workspace && project && level
              ? t('claude.tokenScope', {
                  access: t(writes ? 'claude.tokenWrite' : 'claude.tokenRead'),
                  project: `${workspaceLabel(workspace)} / ${project.name}`,
                  level: levelName(level, common),
                })
              : undefined
          }
        />
      </div>
      <section
        className="mt-6 flex items-start gap-3 rounded-lg border border-border bg-subtle p-4"
        aria-labelledby="claude-check"
      >
        <CircleCheck aria-hidden className="mt-0.5 size-5 shrink-0 text-secondary-text" />
        <div className="grid gap-1 text-sm text-fg-muted">
          <h2 id="claude-check" className="font-semibold text-fg">
            {t('claude.works')}
          </h2>
          <p>
            {t(mcpAvailable ? 'claude.worksMcp' : 'claude.mcpRequiresHttps')}{' '}
            {hooks.includes('context') ? t('claude.worksContext') : ''}{' '}
            {writes ? t('claude.worksWrite') : ''}
          </p>
          <p>
            {t('claude.worksList')}{' '}
            <Link className={link} to={paths.tokens}>
              {settings('shell.you.tokens')}
            </Link>
            . {t('claude.worksRetry')}
          </p>
        </div>
      </section>
    </>
  )
}

function SkillDownload() {
  const { t } = useTranslation('agents')
  return (
    <section className="mt-8 grid gap-3" aria-labelledby="claude-skill">
      <h2 id="claude-skill" className={heading}>
        {t('claude.skillHeading')}
      </h2>
      <div className="flex flex-wrap items-start gap-3 rounded-lg border border-border p-4">
        <Lightbulb aria-hidden className="mt-0.5 size-5 shrink-0 text-secondary-text" />
        <div className="min-w-0 grow basis-64">
          <h3 className="font-semibold">{t('claude.skillTitle')}</h3>
          <p className="mt-1 text-sm text-fg-muted">{t('claude.skillBody')}</p>
          <div className="mt-3 flex flex-wrap gap-1.5">
            {t('claude.skillTopics', { returnObjects: true }).map((topic) => (
              <Badge key={topic}>{topic}</Badge>
            ))}
          </div>
        </div>
        <Button asChild size="sm">
          <a href="/api/v1/mcp/claude-code/skill">
            <Download aria-hidden />
            {t('claude.skillDownload')}
          </a>
        </Button>
      </div>
    </section>
  )
}
