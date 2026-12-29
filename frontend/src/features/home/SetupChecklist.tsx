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
  Search,
  Sparkles,
  Users,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { hasCapability, useInstance, useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useTokens } from '@/features/account/tokens'
import { importPaths } from '@/features/imports/paths'
import { useCreatePage } from '@/features/pages/api'
import { pagePaths } from '@/features/pages/paths'
import { usePagesProbe } from '@/features/pages/ProjectPages'
import { CreateProjectDialog } from '@/features/projects/CreateProjectDialog'
import { CreateDestination } from '@/features/sidebar/CreateDestination'
import { canEditIn } from '@/features/pages/roles'
import { useInvites, useMembers } from '@/features/people/api'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useConnections } from '@/features/sources/api'
import { useModels, useWorkspaceRules } from '@/features/settings/api'
import { sourcePaths } from '@/features/sources/paths'
import { errorMessage } from '@/api/errors'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { audienceOf, buildChecklist, isSettled, indexingSources } from './checklist'
import type { Step, StepId } from './checklist'
import { useReadableItems, useVerifiedAnswer, useWroteContent } from './api'
import { useFirstPage } from './firstPage'
import { InlineAsk } from './InlineAsk'
import { useChecklistDismissed } from './dismissal'
import { useProgress } from './progress'

const glyphs: Record<StepId, LucideIcon> = {
  project: Folder,
  content: FileText,
  browse: Folder,
  shared: BookOpen,
  model: Sparkles,
  answer: MessageCircleQuestion,
  source: Link2,
  invite: Users,
  agent: Bot,
}

/**
 * The way to a first answer you can check, from what the API reports: a project, content, a
 * model and the question. For the people who run the workspace; it disappears once the first
 * question is asked, and stays away once hidden in this browser. A hidden guide reads nothing:
 * its requests start only once it is drawn.
 */
export function SetupChecklist({ workspace }: { workspace: Workspace }) {
  const userId = useMe().data?.user.id
  if (userId === undefined) return null
  return <Dismissable workspace={workspace} userId={userId} />
}

function Dismissable({ workspace, userId }: { workspace: Workspace; userId: string }) {
  const [hidden, hide, show] = useChecklistDismissed(userId, workspace.id)
  if (hidden) return null
  return <Unanswered workspace={workspace} userId={userId} hide={hide} show={show} />
}

type ChecklistProps = {
  workspace: Workspace
  userId: string
  hide: () => void
  show: () => void
}

/** A verified answer ends the guide: the rest of it is read only once there is none. */
function Unanswered(props: ChecklistProps) {
  const verified = useVerifiedAnswer(props.workspace.id)
  // Once drawn it stays: the question that ends it is asked there.
  const [drawn, setDrawn] = useState(false)
  if (!drawn && !verified.isPending && verified.data !== true) setDrawn(true)
  if (drawn) return <Checklist {...props} />
  return verified.isPending ? <Skeleton className="h-40 w-full rounded-lg" /> : null
}

function Checklist({ workspace, userId, hide, show }: ChecklistProps) {
  const { t } = useTranslation('home')
  const { t: tPages } = useTranslation('pages')
  const navigate = useNavigate()
  const workspaceLabel = useWorkspaceLabel()
  const [creatingProject, setCreatingProject] = useState(false)
  // A question asked here keeps its answer on screen, though the guide would otherwise be done.
  const [asked, setAsked] = useState(false)
  const [choosing, setChoosing] = useState(false)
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
  // An answer counts once it finished with a source the person can read, so look inside.
  const verified = useVerifiedAnswer(workspace.id)
  const answered = verified.data

  const chat = models.data?.find((slot) => slot.slot === 'chat')
  // What members see of the workspace's models is its rules: the effective availability.
  const memberChat = rules.data?.models.find((slot) => slot.slot === 'chat')
  const readable = useReadableItems(workspace.id, ceiling)
  const wrote = useWroteContent(workspace.id, userId, audience !== 'reader')
  const [firstProject, rememberFirstPage] = useFirstPage(userId, workspace.id)
  const browsed = useProgress(userId, workspace.id, 'browsed')
  const opened = useProgress(userId, workspace.id, 'opened')
  const indexing =
    connections.data && ceiling !== undefined
      ? indexingSources(connections.data, ceiling)
      : undefined
  const writable = (projects.data ?? []).filter(canEditIn)
  // Where imports and sources go: the project the person made, else the one they can write to.
  const working = writable.find((project) => !project.is_default) ?? writable[0]
  // A page may only go where the person writes and its default level is within their clearance.
  const eligible = writable.filter(
    (project) => project.default_level_rank <= workspace.clearance_rank,
  )
  // With a single destination there is nothing to choose; with several, the picker asks.
  const only = eligible.length === 1 ? eligible[0] : undefined
  const createPage = useCreatePage(only?.id ?? '')
  // The project of the page the person wrote from here, if any, as the guide itself saw it created.
  const contributed = projects.data?.find((project) => project.id === firstProject)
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
    wroteContent: audience === 'editor' ? wrote.data : undefined,
    browsed,
    opened,
    indexingSources: indexing,
    extraProjects: projects.data?.filter((project) => !project.is_default).length,
    writableProject: projects.data ? eligible.length > 0 : undefined,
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
    connections,
    projects,
    rules,
    readable,
    wrote,
    ...pages.failed,
    members,
    invites,
    ...(agentsAvailable ? [tokens] : []),
    verified,
  ].filter((query) => query.isError)

  const core = all.filter((step) => !step.optional)
  const optional = all.filter((step) => step.optional)
  const settled = isSettled(all)
  const finished = all.find((step) => step.id === 'answer')?.done === true
  // The meter counts every row of the guide, the optional ones included.
  const done = all.filter((step) => step.done).length
  // A verified answer ends the guide at once, whatever optional request is still loading or failed.
  const shown = asked || (answered !== true && (!settled || !finished))

  // Nothing shared with a reader yet: say so, and offer the search rather than steps they cannot do.
  const noAccess = audience === 'reader' && projects.data?.length === 0
  const hideSteps = () => {
    hide()
    notify({
      title: t('checklist.hidden'),
      description: t('checklist.hiddenHint'),
      action: { label: t('checklist.undo'), onClick: show },
    })
  }

  if (!shown) return null
  if (noAccess) {
    return (
      <section
        aria-labelledby="checklist-title"
        className="grid gap-3 rounded-lg border border-border px-5 py-4"
      >
        <h2 id="checklist-title" className="font-display text-xl font-semibold tracking-heading">
          {t('checklist.title')}
        </h2>
        <p className="max-w-prose text-fg-muted">{t('checklist.noAccess')}</p>
        <div className="flex flex-wrap items-center gap-3">
          <Button asChild variant="secondary">
            <Link to={paths.search(workspace.slug)}>
              <Search aria-hidden />
              {t('checklist.search')}
            </Link>
          </Button>
          <Button variant="ghost" onClick={hideSteps}>
            {t('checklist.hide')}
          </Button>
        </div>
      </section>
    )
  }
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
  // Nowhere takes the person's pages although they run the workspace: a project that does is next.
  const noDestination = admin && eligible.length === 0

  // The named task itself, not a page that lists where to do it.
  const writePage = () => {
    if (!only) {
      setChoosing(true)
      return
    }
    createPage.mutate(
      { parent_id: null, title: '', kind: 'doc', private: false },
      {
        onSuccess: (page) => {
          rememberFirstPage(page.project_id)
          void navigate(pagePaths.page(workspace.slug, only.slug, page.id), {
            state: { created: true },
          })
        },
        onError: (error) =>
          notify({
            tone: 'error',
            title: tPages('create.failed'),
            description: errorMessage(error),
          }),
      },
    )
  }
  // Where a reader finds what was shared: a project of their own, not the default one first.
  const opening = projects.data?.find((project) => !project.is_default) ?? projects.data?.[0]
  const where: Record<Exclude<StepId, 'answer'>, string> = {
    project: paths.projects(workspace.slug),
    content: working ? paths.project(workspace.slug, working.slug) : paths.projects(workspace.slug),
    browse: paths.projects(workspace.slug),
    shared: opening ? paths.project(workspace.slug, opening.slug) : paths.projects(workspace.slug),
    model: paths.settings(workspace.slug, 'models', 'ws.modelAnswers'),
    source: working
      ? sourcePaths.catalogue(workspace.slug, working.slug)
      : paths.sources(workspace.slug),
    invite: `${paths.people(workspace.slug)}?invite=1`,
    agent: paths.connectAgent(workspace.slug),
  }
  const importFrom = working ? importPaths.start(workspace.slug, working.slug) : where.content

  // Most steps lead to a place; creating a project or a page starts the work right here.
  const action = (step: Step, isNext: boolean) => {
    // The first question is asked in its row, not somewhere else.
    if (step.id === 'answer') return null
    const variant = isNext ? 'primary' : 'secondary'
    const label = t(`checklist.steps.${step.id}.action`)
    const arrow = isNext ? <ArrowRight aria-hidden /> : null
    const noPlace = step.id === 'content' && noDestination
    if (step.id === 'project' || step.id === 'content') {
      return (
        <Button
          variant={variant}
          loading={step.id === 'content' && createPage.isPending}
          onClick={step.id === 'content' && !noPlace ? writePage : () => setCreatingProject(true)}
        >
          {noPlace ? t('checklist.steps.project.action') : label}
          {arrow}
        </Button>
      )
    }
    return (
      <Button asChild variant={variant}>
        <Link to={where[step.id]}>
          {label}
          {arrow}
        </Link>
      </Button>
    )
  }

  const row = (step: Step & { done: boolean }, withBody: boolean) => {
    const Glyph = glyphs[step.id]
    const isNext = step === next
    // The question's field spans the row once the model and readable content are there.
    const asking = step.id === 'answer' && !step.wait
    return (
      <li
        key={step.id}
        className={cn(
          'flex flex-wrap items-start gap-x-4 gap-y-3 border-b border-border px-5 py-4 last:border-b-0',
          !asking && 'sm:flex-nowrap',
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
            <p className="mt-0.5 text-fg-muted">
              {step.id === 'content' && noDestination
                ? t('checklist.steps.content.noDestination')
                : t(`checklist.steps.${step.id}.body`)}
            </p>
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
              {action(step, isNext)}
              {step.id === 'content' ? (
                <Link
                  to={importFrom}
                  className="text-sm font-semibold underline underline-offset-4"
                >
                  {t('checklist.steps.content.alt')}
                </Link>
              ) : null}
            </>
          )}
        </div>
        {asking ? (
          <div className="ml-11 min-w-0 basis-full">
            <InlineAsk
              workspace={workspace}
              project={contributed}
              admin={admin}
              onAsked={() => setAsked(true)}
            />
          </div>
        ) : null}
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
          <Button size="sm" variant="ghost" onClick={hideSteps}>
            {t('checklist.hide')}
          </Button>
        </div>
        <p className="text-fg-muted">{t('checklist.lead')}</p>
        <div className="flex items-center gap-3 text-sm text-fg-subtle tabular-nums">
          <span aria-hidden className="flex gap-1">
            {all.map((step) => (
              <i
                key={step.id}
                className={cn(
                  'h-0.5 w-5 rounded-full',
                  step.done ? 'bg-secondary-text' : 'bg-border',
                )}
              />
            ))}
          </span>
          {t('checklist.progress', { done, total: all.length })}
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
      {choosing ? (
        <CreateDestination
          initial="page"
          workspaces={[workspace]}
          projects={projects.data ?? []}
          userId={userId}
          current={workspace}
          onClose={() => setChoosing(false)}
          onPageCreated={rememberFirstPage}
        />
      ) : null}
      {creatingProject ? (
        <CreateProjectDialog
          workspace={workspace}
          workspaceLabel={workspaceLabel(workspace)}
          open
          onOpenChange={setCreatingProject}
        />
      ) : null}
    </section>
  )
}
