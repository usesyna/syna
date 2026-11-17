import { useQueryClient } from '@tanstack/react-query'
import { MessageSquareOff, PanelLeft, Shield, SquarePen } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMatch, useNavigate, useSearchParams } from 'react-router'
import { isApiError } from '@/api/client'
import { isAdminRole, useDefaultProject, useProjects, useWorkspaces } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { modKeyLabel } from '@/components/ui/Kbd'
import { Mark } from '@/components/ui/Mark'
import { Skeleton } from '@/components/ui/Skeleton'
import { iconSm } from '@/components/ui/icon'
import { MemoryDetail } from '@/features/memories/MemoryDetail'
import { canEdit } from '@/features/pages/roles'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { askKeys, useConversation, usePreferences, useSuggestions } from './api'
import type { AskRequest, AskSource, AskTurn, ConversationDetail } from './api'
import { Composer, ScopeMenu } from './Composer'
import { Conversations } from './Conversations'
import { askPaths } from './paths'
import { PrivacyDialog } from './PrivacyDialog'
import {
  logsUnanswered,
  scopeFromParams,
  scopeOfConversation,
  scopeParams,
  scopeRequest,
} from './scope'
import type { Scope } from './scope'
import { useSourceTargets } from './sourceLinks'
import { Turn } from './Turn'
import type { TurnContext, TurnView } from './Turn'
import { useLiveAnswer } from './useLiveAnswer'
import type { LiveTurn } from './useLiveAnswer'

// The conversations column docks beside the thread from this width.
const COLUMN_DOCKED = '(min-width: 64rem)'

export function AskPage() {
  const { t } = useTranslation('ask')
  const conversationId = useMatch('/w/:workspace/ask/:conversationId')?.params.conversationId
  const workspace = useCurrentWorkspace()
  const workspaceName = useWorkspaceLabel()(workspace)
  const projects = useProjects(workspace.id).data
  const workspaces = useWorkspaces()
  const defaultProject = useDefaultProject(workspace.id)
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const preferences = usePreferences().data
  const narrow = useMediaQuery(NARROW_SCREEN)
  const docked = useMediaQuery(COLUMN_DOCKED)
  const targets = useSourceTargets()
  const conversation = useConversation(conversationId)
  usePageTitle(
    conversation.data?.title ? { label: t('title'), href: paths.ask(workspace.slug) } : t('title'),
    ...(conversation.data?.title ? [conversation.data.title] : []),
  )

  const scope: Scope = conversation.data
    ? scopeOfConversation(conversation.data, projects)
    : scopeFromParams(params, projects)
  const isAdmin = isAdminRole(workspace.role)
  const editsProjects = (projects ?? []).some((project) => canEdit(project.role))
  const seesHealth = isAdmin || editsProjects
  const seesHealthHere =
    isAdmin ||
    (scope.kind === 'project' && canEdit(projects?.find((p) => p.id === scope.project.id)?.role))

  const [draft, setDraft] = useState('')
  const [sourcesOnly, setSourcesOnly] = useState(false)
  const [listOpen, setListOpen] = useState(false)
  const [privacyOpen, setPrivacyOpen] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  // Saved turns keep the key and the searched query of their live turn: no remount, no jump.
  const [kept, setKept] = useState<Record<string, { key: string; query: string | null }>>({})
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const stick = useRef(true)
  const ownNavigation = useRef(false)

  const focusComposer = useCallback((select = false) => {
    requestAnimationFrame(() => {
      const input = inputRef.current
      if (!input || document.querySelector('[role="dialog"][data-state="open"]')) return
      input.focus()
      if (select) input.select()
    })
  }, [])

  const onResult = (turn: AskTurn, live: LiveTurn, request: AskRequest) => {
    setKept((current) => ({ ...current, [turn.id]: { key: live.key, query: live.query } }))
    const id = turn.conversation_id
    queryClient.setQueryData<ConversationDetail>(askKeys.conversation(id), (detail) =>
      detail
        ? { ...detail, updated_at: turn.created_at, turns: [...detail.turns, turn] }
        : {
            id,
            title: turn.question.slice(0, 120),
            workspace_id: request.workspace_id ?? null,
            project_id: request.project_id ?? null,
            created_at: turn.created_at,
            updated_at: turn.created_at,
            turns: [turn],
          },
    )
    void queryClient.invalidateQueries({ queryKey: askKeys.conversations })
    if (id !== conversationId) {
      ownNavigation.current = true
      // Outside a transition: the next question must already see the new address.
      void navigate(askPaths.conversation(workspace.slug, id), {
        replace: !conversationId,
        flushSync: true,
      })
    }
    setAnnouncement(announce(turn, t))
    focusComposer()
  }

  const live = useLiveAnswer({
    onResult,
    onRestore: (question) => {
      setDraft(question)
      focusComposer()
    },
  })
  const { reset } = live

  // A conversation of another workspace opens there, where its sources and scope belong.
  const elsewhere = workspaces.find(
    (item) => item.id === conversation.data?.workspace_id && item.id !== workspace.id,
  )
  useEffect(() => {
    if (elsewhere && conversationId) {
      void navigate(askPaths.conversation(elsewhere.slug, conversationId), { replace: true })
    }
  }, [elsewhere, conversationId, navigate])

  // Opening another conversation leaves the one being answered.
  useEffect(() => {
    if (ownNavigation.current) {
      ownNavigation.current = false
      return
    }
    reset()
    stick.current = true
  }, [conversationId, reset])

  const ask = (text: string, options: { scope?: Scope; fresh?: boolean } = {}) => {
    const question = text.trim()
    if (!question || live.busy) return
    const fresh = options.fresh || !conversationId
    const target = options.scope ?? scope
    if (fresh && conversationId) {
      ownNavigation.current = true
      void navigate(`${paths.ask(workspace.slug)}?${scopeParams(new URLSearchParams(), target)}`, {
        flushSync: true,
      })
    }
    stick.current = true
    setDraft('')
    setAnnouncement(t('live.asking'))
    void live.ask({
      question,
      mode: sourcesOnly ? 'sources_only' : 'answer',
      // A conversation keeps its own scope: only new ones say where to search.
      ...(fresh ? scopeRequest(target, workspace) : { conversation_id: conversationId }),
    })
  }

  // A question handed over by the command palette or another screen (?q=…).
  const handed = params.get('q')
  const handledHanded = useRef<string | null>(null)
  useEffect(() => {
    if (!handed || (params.get('project') && !projects)) return
    // After mounting has settled, so that a remount does not stop the question.
    const timer = window.setTimeout(() => {
      if (handledHanded.current === handed) return
      handledHanded.current = handed
      const next = new URLSearchParams(params)
      next.delete('q')
      setParams(next, { replace: true })
      ask(handed, { fresh: true })
    })
    return () => window.clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [handed, projects])

  const turns = conversationId ? (conversation.data?.turns ?? []) : []
  const views: TurnView[] = turns.map((turn) => ({
    key: kept[turn.id]?.key ?? turn.id,
    question: turn.question,
    query: kept[turn.id]?.query ?? null,
    phase: 'done',
    text: turn.answer ?? '',
    sources: turn.sources,
    mode: turn.mode,
    turn,
  }))
  if (live.live) views.push({ ...live.live, turn: null })

  // Follows the answer while it is written, unless the person scrolled up to read.
  useLayoutEffect(() => {
    const element = scroller.current
    if (element && stick.current) element.scrollTop = element.scrollHeight
  }, [live.live?.text, live.live?.phase, live.live?.sources, turns.length])

  const openSource = (source: AskSource) => {
    const found = targets.target(source)
    if (found.kind === 'link') void navigate(found.href)
    else if (found.kind === 'panel') {
      if (narrow) void navigate(paths.memory(workspace.slug, found.itemId))
      else {
        const next = new URLSearchParams(params)
        next.set('item', found.itemId)
        setParams(next)
      }
    }
  }
  const panelItem = params.get('item')
  const closePanel = () => {
    const next = new URLSearchParams(params)
    next.delete('item')
    setParams(next)
  }

  const startNew = () => {
    setListOpen(false)
    setDraft('')
    void navigate(`${paths.ask(workspace.slug)}?${scopeParams(new URLSearchParams(), scope)}`)
    focusComposer()
  }

  const context: TurnContext = {
    conversationId: conversationId ?? null,
    canWiden: scope.kind !== 'all',
    isAdmin,
    seesHealth: seesHealthHere,
    logs: logsUnanswered(scope, preferences?.log_questions),
    onAskAgain: (question) => ask(question),
    onRephrase: (question) => {
      setDraft(question)
      focusComposer(true)
    },
    onWiden: (question) => ask(question, { scope: { kind: 'all' }, fresh: true }),
    onOpenSource: openSource,
  }

  const lastQuestion = views.at(-1)?.question
  const notFound = conversationId && conversation.isError && isApiError(conversation.error, 404)

  const list = (
    <Conversations
      currentId={conversationId}
      onNew={startNew}
      onDeletedCurrent={startNew}
      onPrivacy={() => {
        setListOpen(false)
        setPrivacyOpen(true)
      }}
      seesHealth={seesHealth}
    />
  )

  return (
    <div className="flex h-full min-h-0">
      {docked ? (
        <aside
          aria-label={t('list.title')}
          className="flex w-68 shrink-0 flex-col border-r border-border bg-panel"
        >
          {list}
        </aside>
      ) : (
        <DialogPrimitive.Root open={listOpen} onOpenChange={setListOpen}>
          <DialogPrimitive.Portal>
            <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-overlay" />
            <DialogPrimitive.Content
              aria-describedby={undefined}
              onOpenAutoFocus={(event) => {
                // Straight to the search, without a tooltip popping on the first button.
                event.preventDefault()
                document.querySelector<HTMLElement>('[role="dialog"] input[type="search"]')?.focus()
              }}
              className="fixed inset-y-0 left-0 z-40 flex w-80 max-w-[calc(100vw-3rem)] flex-col bg-panel shadow-dialog outline-none transition-[opacity,translate] duration-(--duration-base) ease-out starting:-translate-x-3 starting:opacity-0 motion-reduce:transition-none"
            >
              <DialogPrimitive.Title className="sr-only">{t('list.title')}</DialogPrimitive.Title>
              {list}
            </DialogPrimitive.Content>
          </DialogPrimitive.Portal>
        </DialogPrimitive.Root>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        {docked ? null : (
          <div className="flex shrink-0 items-center gap-1 border-b border-border px-3 py-1.5">
            <Button variant="ghost" size="sm" onClick={() => setListOpen(true)}>
              <PanelLeft aria-hidden />
              {t('list.title')}
            </Button>
            <IconButton
              label={t('list.new')}
              icon={<SquarePen aria-hidden />}
              onClick={startNew}
              className="ml-auto"
            />
          </div>
        )}

        <div
          ref={scroller}
          onScroll={(event) => {
            const element = event.currentTarget
            stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 72
          }}
          className="min-h-0 flex-1 overflow-y-auto [overflow-anchor:none]"
        >
          <div className="mx-auto w-full max-w-[calc(var(--measure)+4rem)] px-5 pt-8 pb-12 sm:px-8 sm:pt-12">
            {notFound ? (
              <EmptyState
                icon={MessageSquareOff}
                titleAs="h2"
                title={t('notFound.title')}
                description={t('notFound.body')}
                actions={
                  <Button variant="primary" onClick={startNew}>
                    {t('list.new')}
                  </Button>
                }
              />
            ) : conversationId && conversation.isError ? (
              <LoadError error={conversation.error} onRetry={() => void conversation.refetch()} />
            ) : conversationId && conversation.isPending && !live.live ? (
              <ThreadSkeleton />
            ) : views.length ? (
              <div className="grid gap-12">
                {views.map((view, index) => (
                  <div
                    key={view.key}
                    className={index ? 'border-t border-border pt-10' : undefined}
                  >
                    <Turn view={view} context={context} />
                  </div>
                ))}
              </div>
            ) : (
              <Welcome
                projectId={scope.kind === 'project' ? scope.project.id : defaultProject?.id}
                onAsk={(question) => ask(question)}
              />
            )}
          </div>
        </div>

        <div className="shrink-0 px-4 pt-2 pb-4 sm:px-8">
          <div className="mx-auto w-full max-w-(--measure)">
            <Composer
              inputRef={inputRef}
              value={draft}
              onChange={setDraft}
              onSubmit={() => ask(draft)}
              onStop={live.stop}
              busy={live.busy}
              onEditLast={lastQuestion ? () => setDraft(lastQuestion) : undefined}
              sourcesOnly={sourcesOnly}
              onSourcesOnly={setSourcesOnly}
              notice={live.notice}
              onNoticeDone={live.clearNotice}
              placeholder={views.length ? t('composer.followUp') : t('composer.placeholder')}
              scope={
                <ScopeMenu
                  scope={scope}
                  locked={Boolean(conversationId)}
                  workspaceName={workspaceName}
                  projects={projects ?? []}
                  onChange={(next) => setParams(scopeParams(params, next), { replace: true })}
                />
              }
            />
          </div>
        </div>
      </div>

      {!narrow ? (
        <DialogPrimitive.Root
          open={Boolean(panelItem)}
          onOpenChange={(open) => {
            if (!open) closePanel()
          }}
        >
          <DialogPrimitive.Portal>
            <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-overlay" />
            <DialogPrimitive.Content
              data-memory-sheet
              aria-describedby={undefined}
              className="fixed inset-y-0 right-0 z-40 w-120 max-w-full overflow-y-auto bg-panel shadow-dialog outline-none transition-[opacity,translate] duration-(--duration-base) ease-out starting:translate-x-4 starting:opacity-0 motion-reduce:transition-none"
            >
              <DialogPrimitive.Title className="sr-only">
                {t('sources.panel')}
              </DialogPrimitive.Title>
              {panelItem ? (
                <MemoryDetail
                  key={panelItem}
                  itemId={panelItem}
                  variant="panel"
                  hrefFor={(itemId) => paths.memory(workspace.slug, itemId)}
                  onClose={closePanel}
                />
              ) : null}
            </DialogPrimitive.Content>
          </DialogPrimitive.Portal>
        </DialogPrimitive.Root>
      ) : null}

      <PrivacyDialog open={privacyOpen} onOpenChange={setPrivacyOpen} />
      <div aria-live="polite" className="sr-only">
        {announcement}
      </div>
    </div>
  )
}

/** What a screen reader hears when an answer is ready: the outcome, then the text. */
function announce(turn: AskTurn, t: ReturnType<typeof useTranslation<'ask'>>['t']): string {
  if (turn.outcome === 'answered' && turn.answer) {
    return `${t('live.answered')} ${turn.answer.replace(/\s*\[[\d,\s;]+\]/g, '')}`
  }
  if (turn.outcome === 'not_covered') return t('notCovered.title')
  if (turn.outcome === 'no_model') return t('noModel.title')
  if (turn.outcome === 'sources_only') return t('sourcesOnly.lead')
  return t('providerError.title')
}

function ThreadSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="grid gap-4">
      <span className="sr-only">{t('ui.loading')}</span>
      <Skeleton className="h-6 w-2/3" />
      <Skeleton className="mt-4 h-3 w-full" />
      <Skeleton className="h-3 w-11/12" />
      <Skeleton className="h-3 w-4/5" />
    </div>
  )
}

/** A new question: what Ask Syna does, what it can read, and a few places to start. */
function Welcome({
  projectId,
  onAsk,
}: {
  projectId: string | undefined
  onAsk: (question: string) => void
}) {
  const { t } = useTranslation('ask')
  const suggestions = useSuggestions(projectId).data?.items ?? []
  return (
    <div className="pt-[6vh]">
      <Mark size={28} className="text-fg" />
      <h1 className="mt-5 font-display text-3xl leading-tight font-bold tracking-display">
        {t('title')}
      </h1>
      <p className="mt-3 max-w-(--measure) text-lg leading-relaxed text-fg-muted">
        {t('welcome.what')}
      </p>
      <p className="mt-4 flex max-w-(--measure) items-start gap-2 text-sm text-fg-subtle">
        <Shield aria-hidden className={`${iconSm} mt-0.5 shrink-0`} />
        {t('welcome.honest')}
      </p>
      {suggestions.length ? (
        <section aria-labelledby="ask-suggestions" className="mt-10">
          <h2 id="ask-suggestions" className="text-xs font-semibold text-fg-subtle">
            {t('welcome.suggestions')}
          </h2>
          <ul className="mt-2 grid border-t border-border">
            {suggestions.map((item) => {
              const question = t('welcome.about', { title: item.title })
              return (
                <li key={item.item_id} className="border-b border-border">
                  <button
                    type="button"
                    onClick={() => onAsk(question)}
                    className="flex w-full cursor-pointer items-center gap-3 py-3 text-left text-md text-fg-muted transition-colors duration-(--duration-fast) ease-out hover:text-fg focus-visible:outline-2 focus-visible:outline-focus"
                  >
                    <span className="min-w-0 flex-1 truncate">{question}</span>
                    <span aria-hidden className="text-fg-subtle">
                      ↵
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </section>
      ) : null}
      <p className="mt-10 text-xs text-fg-subtle">
        {t('welcome.shortcut', { keys: `${modKeyLabel()}J` })}
      </p>
    </div>
  )
}
