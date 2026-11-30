import {
  ArrowRight,
  Bot,
  Check,
  ChevronRight,
  FileText,
  Folder,
  Link2,
  MessageCircleQuestion,
  ShieldCheck,
  Sparkles,
  Users,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { hasCapability, useDefaultProject, useInstance, useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useTokens } from '@/features/account/tokens'
import { useConversations } from '@/features/ask/api'
import { useHasPages } from '@/features/pages/ProjectPages'
import { useInvites, useMembers } from '@/features/people/api'
import { useConnections } from '@/features/sources/api'
import { useModels } from '@/features/settings/api'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { buildChecklist, isSettled } from './checklist'
import type { Step, StepId } from './checklist'
import { useChecklistDismissed } from './dismissal'

const glyphs: Record<StepId, LucideIcon> = {
  project: Folder,
  content: FileText,
  model: Sparkles,
  answer: MessageCircleQuestion,
  source: Link2,
  invite: Users,
  twoStep: ShieldCheck,
  agent: Bot,
}

/**
 * The way to a first answer you can check, from what the API reports: a project, content, a
 * model and the question. For the people who run the workspace; it disappears once the first
 * question is asked, and stays away once hidden in this browser.
 */
export function SetupChecklist({
  workspace,
  quiet = false,
}: {
  workspace: Workspace
  /** Under the ways to begin: no filled button, and no source step (they offer it). */
  quiet?: boolean
}) {
  const { t } = useTranslation('home')
  const me = useMe().data
  const userId = me?.user.id ?? ''
  const [hidden, hide] = useChecklistDismissed(userId, workspace.id)
  const instance = useInstance()
  const isCompany = workspace.kind === 'company'
  const models = useModels(workspace.id)
  const connections = useConnections(workspace.id)
  const members = useMembers(workspace.id, isCompany)
  const invites = useInvites(workspace.id, isCompany)
  const agentsAvailable = hasCapability(instance.data, 'mcp')
  const tokens = useTokens()
  const projects = useProjects(workspace.id)
  const defaultProject = useDefaultProject(workspace.id)
  const hasPages = useHasPages(workspace.id)
  const conversations = useConversations('', workspace.id)

  const chat = models.data?.find((slot) => slot.slot === 'chat')
  const all = buildChecklist({
    kind: workspace.kind,
    // A workspace may bring its own key; the instance default counts when it cannot be read.
    modelConfigured: chat
      ? chat.configured
      : models.isError
        ? instance.data?.services?.chat_model
        : undefined,
    sourceCount: connections.data?.length,
    extraProjects: projects.data?.filter((project) => !project.is_default).length,
    hasPages,
    conversations: conversations.data?.total,
    memberCount: isCompany ? members.data?.length : undefined,
    pendingInvites: isCompany ? invites.data?.length : undefined,
    hasPassword: me?.user.has_password ?? false,
    twoStepEnabled: me?.user.two_step_enabled ?? false,
    twoStepAvailable: hasCapability(instance.data, 'two_step_verification'),
    agentsAvailable,
    agentCalls: agentsAvailable
      ? tokens.data?.reduce((total, token) => total + token.mcp_calls, 0)
      : undefined,
  })

  // Under the ways to begin, connecting a source is already offered by its own card.
  const steps = quiet ? all.filter((step) => step.id !== 'source') : all
  const core = steps.filter((step) => !step.optional)
  const optional = steps.filter((step) => step.optional)
  const settled = isSettled(steps)
  const answered = steps.find((step) => step.id === 'answer')?.done === true
  const done = core.filter((step) => step.done).length
  const shown = !hidden && Boolean(me) && (!settled || !answered)

  if (!shown) return null
  if (!settled) {
    return <Skeleton className="h-40 w-full rounded-lg" />
  }
  const next = quiet ? undefined : core.find((step) => !step.done && !step.wait)

  const where: Record<StepId, string> = {
    project: paths.projects(workspace.slug),
    content: defaultProject
      ? paths.project(workspace.slug, defaultProject.slug)
      : paths.projects(workspace.slug),
    model: paths.settings(workspace.slug, 'models'),
    answer: paths.ask(workspace.slug),
    source: paths.sources(workspace.slug),
    invite: paths.people(workspace.slug),
    twoStep: paths.security,
    agent: paths.connectAgent(workspace.slug),
  }

  const row = (step: Step & { done: boolean }, withBody: boolean) => {
    const Glyph = glyphs[step.id]
    const isNext = step === next
    return (
      <li
        key={step.id}
        className={cn(
          'flex flex-wrap items-start gap-x-4 gap-y-3 border-b border-border px-5 py-4 last:border-b-0 sm:flex-nowrap',
          isNext && 'bg-secondary-soft/40',
        )}
      >
        <span
          aria-hidden
          className={cn(
            'mt-0.5 grid size-7 shrink-0 place-items-center rounded-md border',
            step.done
              ? 'border-transparent bg-success-soft text-success-text'
              : 'border-border-control text-fg-subtle',
          )}
        >
          {step.done ? <Check className={iconSm} /> : <Glyph className={iconSm} />}
        </span>
        <div className="min-w-0 flex-1 basis-60">
          <h3 className={cn('font-semibold', step.done && 'text-fg-muted')}>
            {t(`checklist.steps.${step.id}.title`)}
          </h3>
          {withBody && !step.done ? (
            <p className="mt-0.5 text-fg-muted">{t(`checklist.steps.${step.id}.body`)}</p>
          ) : null}
        </div>
        <div className="ml-11 flex items-center gap-3 sm:ml-0">
          {step.done ? (
            <span className="text-sm font-semibold text-fg-muted">{t('checklist.done')}</span>
          ) : step.wait ? (
            <span className="text-sm font-semibold text-fg-muted">
              {t(`checklist.waits.${step.wait}`)}
            </span>
          ) : (
            <>
              <Button asChild variant={isNext ? 'primary' : 'secondary'}>
                <Link to={where[step.id]}>
                  {t(`checklist.steps.${step.id}.action`)}
                  {isNext ? <ArrowRight aria-hidden /> : null}
                </Link>
              </Button>
              {step.id === 'content' ? (
                <Link
                  to={paths.sources(workspace.slug)}
                  className="text-sm font-semibold underline underline-offset-4"
                >
                  {t('checklist.steps.content.alt')}
                </Link>
              ) : null}
            </>
          )}
        </div>
      </li>
    )
  }

  return (
    <section aria-labelledby="checklist-title" className="rounded-lg border border-border">
      <header className="grid gap-3 border-b border-border px-5 py-4">
        <div className="flex items-baseline justify-between gap-4">
          <h2 id="checklist-title" className="font-display text-xl font-semibold tracking-heading">
            {t('checklist.title')}
          </h2>
          <Button size="sm" variant="ghost" onClick={hide}>
            {t('checklist.hide')}
          </Button>
        </div>
        <p className="text-fg-muted">{t('checklist.lead')}</p>
        <div className="flex items-center gap-3 text-sm text-fg-subtle tabular-nums">
          <span aria-hidden className="flex gap-1">
            {core.map((step) => (
              <i
                key={step.id}
                className={cn('h-0.5 w-5 rounded-full', step.done ? 'bg-secondary' : 'bg-border')}
              />
            ))}
          </span>
          {t('checklist.progress', { done, total: core.length })}
        </div>
      </header>
      <ol>{core.map((step) => row(step as Step & { done: boolean }, step === next))}</ol>
      {optional.length ? (
        <details className="group border-t border-border">
          <summary className="flex cursor-pointer items-center gap-2 px-5 py-3.5 font-semibold">
            <ChevronRight className={cn(iconSm, 'transition-transform group-open:rotate-90')} />
            {t('checklist.optional')}
          </summary>
          <p className="px-5 pb-2 text-sm text-fg-muted">{t('checklist.optionalHint')}</p>
          <ol>{optional.map((step) => row(step as Step & { done: boolean }, true))}</ol>
        </details>
      ) : null}
      <p className="border-t border-border px-5 py-2.5 text-sm text-fg-muted">
        {t('checklist.foot')}
      </p>
    </section>
  )
}
