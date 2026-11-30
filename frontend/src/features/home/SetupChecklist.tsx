import {
  ArrowRight,
  Bot,
  BookOpen,
  Check,
  ChevronRight,
  FileText,
  Folder,
  Link2,
  MessageCircleQuestion,
  Sparkles,
  Users,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueries } from '@tanstack/react-query'
import { Link } from 'react-router'
import { hasCapability, useInstance, useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useTokens } from '@/features/account/tokens'
import { askKeys, getConversation, useConversations } from '@/features/ask/api'
import { usePagesProbe } from '@/features/pages/ProjectPages'
import { canEditIn } from '@/features/pages/roles'
import { useInvites, useMembers } from '@/features/people/api'
import { useConnections } from '@/features/sources/api'
import { useModels, useWorkspaceRules } from '@/features/settings/api'
import { sourcePaths } from '@/features/sources/paths'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import {
  audienceOf,
  buildChecklist,
  hasVerifiedAnswer,
  isSettled,
  indexingSources,
} from './checklist'
import type { Step, StepId } from './checklist'
import { useReadableItems } from './api'
import { useChecklistDismissed } from './dismissal'

/** How many conversations are opened at a time to look for a first answer. */
const SCAN = 10

const glyphs: Record<StepId, LucideIcon> = {
  project: Folder,
  content: FileText,
  browse: BookOpen,
  model: Sparkles,
  answer: MessageCircleQuestion,
  source: Link2,
  invite: Users,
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
  /** Under the ways to begin: the next step stays marked but has no filled button, and no source step (they offer it). */
  quiet?: boolean
}) {
  const { t } = useTranslation('home')
  const me = useMe().data
  const userId = me?.user.id ?? ''
  const [hidden, hide, show] = useChecklistDismissed(userId, workspace.id)
  const notify = useToast()
  const instance = useInstance()
  const isCompany = workspace.kind === 'company'
  const audience = audienceOf(workspace.role) ?? 'reader'
  const admin = audience === 'admin'
  const models = useModels(workspace.id, admin)
  const rules = useWorkspaceRules(workspace.id)
  const connections = useConnections(workspace.id)
  const members = useMembers(workspace.id, isCompany && admin)
  const invites = useInvites(workspace.id, isCompany && admin)
  const agentsAvailable = hasCapability(instance.data, 'mcp')
  const tokens = useTokens()
  const projects = useProjects(workspace.id)
  // What the model may process: above this level a page or a source never reaches an answer.
  const ceiling = rules.data ? (rules.data.external_processing_max_rank ?? null) : undefined
  const pages = usePagesProbe(workspace.id, ceiling ?? null)
  // A page tree that could not be read says nothing about whether there are pages.
  const hasPages = pages.found ? true : pages.pending || pages.failed.length ? undefined : false
  const conversations = useConversations('', workspace.id)
  // An answer counts once it finished with a source the person can read, so look inside. The
  // history is read a few conversations at a time, until one qualifies or none is left.
  const history = conversations.data?.items ?? []
  const [scanned, setScanned] = useState(SCAN)
  const details = useQueries({
    queries: history.slice(0, scanned).map((conversation) => ({
      queryKey: askKeys.conversation(conversation.id),
      queryFn: ({ signal }: { signal?: AbortSignal }) => getConversation(conversation.id, signal),
      retry: false,
    })),
  })
  const found = details.some((detail) => detail.data && hasVerifiedAnswer(detail.data))
  const reading = details.some((detail) => detail.isPending)
  const more = scanned < history.length
  useEffect(() => {
    if (!found && !reading && more) setScanned((count) => count + SCAN)
  }, [found, reading, more])
  // A conversation that could not be read may hold the answer: it stays unknown, not "none".
  const answered = !conversations.data
    ? undefined
    : found
      ? true
      : reading || more || details.some((detail) => detail.isError)
        ? undefined
        : false

  const chat = models.data?.find((slot) => slot.slot === 'chat')
  // What members see of the workspace's models is its rules: the effective availability.
  const memberChat = rules.data?.models.find((slot) => slot.slot === 'chat')
  const readable = useReadableItems(workspace.id, ceiling)
  const indexing =
    connections.data && ceiling !== undefined
      ? indexingSources(connections.data, ceiling)
      : undefined
  const writable = (projects.data ?? []).filter(canEditIn)
  // Where the first content goes: the project the person made, else the one they can write to.
  const working = writable.find((project) => !project.is_default) ?? writable[0]
  const all = buildChecklist({
    kind: workspace.kind,
    audience,
    // A workspace may bring its own key; the instance default counts when it cannot be read.
    modelConfigured: admin
      ? chat
        ? chat.configured
        : models.isError
          ? instance.data?.services?.chat_model
          : undefined
      : memberChat
        ? memberChat.configured
        : instance.data?.services?.chat_model,
    sourceCount: connections.data?.length,
    readableItems: readable.data,
    indexingSources: indexing,
    extraProjects: projects.data?.filter((project) => !project.is_default).length,
    writableProject: projects.data ? writable.length > 0 : undefined,
    hasPages,
    answered,
    memberCount: isCompany && admin ? members.data?.length : undefined,
    pendingInvites: isCompany && admin ? invites.data?.length : undefined,
    agentsAvailable,
    agentCalls: agentsAvailable
      ? tokens.data?.reduce((total, token) => total + token.mcp_calls, 0)
      : undefined,
  })

  // A request that failed leaves its steps unknown: say so and let the person ask again.
  const failed = [
    conversations,
    connections,
    projects,
    rules,
    readable,
    ...pages.failed,
    members,
    invites,
    ...(agentsAvailable ? [tokens] : []),
    ...details,
  ].filter((query) => query.isError)

  // Under the ways to begin, connecting a source is already offered by its own card.
  const steps = quiet ? all.filter((step) => step.id !== 'source') : all
  const core = steps.filter((step) => !step.optional)
  const optional = steps.filter((step) => step.optional)
  const settled = isSettled(steps)
  const finished = steps.find((step) => step.id === 'answer')?.done === true
  const done = core.filter((step) => step.done).length
  const shown = !hidden && Boolean(me) && (!settled || !finished)

  if (!shown) return null
  if (!settled) {
    return failed.length ? (
      <section
        role="alert"
        aria-labelledby="checklist-title"
        className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border px-5 py-4"
      >
        <div>
          <h2 id="checklist-title" className="font-semibold">
            {t('checklist.title')}
          </h2>
          <p className="text-fg-muted">{t('checklist.failed')}</p>
        </div>
        <Button variant="secondary" onClick={() => failed.forEach((query) => void query.refetch())}>
          {t('checklist.retry')}
        </Button>
      </section>
    ) : (
      <Skeleton className="h-40 w-full rounded-lg" />
    )
  }
  const next = core.find((step) => !step.done && !step.wait)

  const where: Record<StepId, string> = {
    project: paths.projects(workspace.slug),
    content: working ? paths.project(workspace.slug, working.slug) : paths.projects(workspace.slug),
    browse: paths.projects(workspace.slug),
    model: paths.settings(workspace.slug, 'models'),
    // Content counts across the workspace, so the question is asked there too.
    answer: paths.ask(workspace.slug),
    source: working
      ? sourcePaths.catalogue(workspace.slug, working.slug)
      : paths.sources(workspace.slug),
    invite: paths.people(workspace.slug),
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
          isNext && 'bg-subtle',
        )}
      >
        <span
          aria-hidden
          className={cn(
            'mt-0.5 grid size-7 shrink-0 place-items-center rounded-md border',
            step.done
              ? 'border-transparent bg-secondary-soft text-secondary-text'
              : isNext
                ? 'border-border-strong text-secondary-text'
                : 'border-border text-fg-subtle',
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
              <Button asChild variant={isNext && !quiet ? 'primary' : 'secondary'}>
                <Link to={where[step.id]}>
                  {t(`checklist.steps.${step.id}.action`)}
                  {isNext ? <ArrowRight aria-hidden /> : null}
                </Link>
              </Button>
              {step.id === 'content' ? (
                <Link
                  to={where.source}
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
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              hide()
              notify({
                title: t('checklist.hidden'),
                description: t('checklist.hiddenHint'),
                action: { label: t('checklist.undo'), onClick: show },
              })
            }}
          >
            {t('checklist.hide')}
          </Button>
        </div>
        <p className="text-fg-muted">{t('checklist.lead')}</p>
        <div className="flex items-center gap-3 text-sm text-fg-subtle tabular-nums">
          <span aria-hidden className="flex gap-1">
            {core.map((step) => (
              <i
                key={step.id}
                className={cn(
                  'h-0.5 w-5 rounded-full',
                  step.done ? 'bg-secondary-text' : 'bg-border',
                )}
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
