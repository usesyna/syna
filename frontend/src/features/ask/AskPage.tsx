import { useQueryClient } from '@tanstack/react-query'
import { MessageSquareOff, PanelRight, SquarePen } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMatch, useNavigate, useSearchParams } from 'react-router'
import { isApiError } from '@/api/client'
import {
  isAdminRole,
  useDefaultProject,
  useInstance,
  useProjects,
  useWorkspaces,
} from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { modKeyLabel } from '@/components/ui/Kbd'
import { Mark } from '@/components/ui/Mark'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { MemoryDetail } from '@/features/memories/MemoryDetail'
import { useModels } from '@/features/settings/api'
import { ServiceNotice } from '@/features/notices/ServiceNotice'
import { canEdit } from '@/features/pages/roles'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { useShell } from '@/features/shell/ShellContext'
import { ToolPage } from '@/features/shell/ToolPage'
import { TopBarSlot, useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { askKeys, useConversation, useConversations, usePreferences, useSuggestions } from './api'
import type { AskRequest, AskSource, AskTurn, ConversationDetail } from './api'
import { Composer, KeyHint, SCOPE_ID, ScopeMenu } from './Composer'
import { Conversations } from './Conversations'
import { askPaths } from './paths'
import { agentUnavailable, learnedTools, requestMode } from './agentMode'
import { PrivacyDialog } from './PrivacyDialog'
import {
  logsUnanswered,
  scopeFromParams,
  scopeOfConversation,
  scopeParams,
  scopeRequest,
} from './scope'
import type { Scope } from './scope'
import { isScopeShortcut } from './shortcut'
import { useSourceTargets } from './sourceLinks'
import { focusAnswer, Thread, useFollowAnswer } from './Thread'
import type { TurnContext, TurnView } from './Turn'
import { useLiveAnswer } from './useLiveAnswer'
import type { LiveTurn } from './useLiveAnswer'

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
  // The instance admin may have turned agent mode off for everyone.
  const agentEnabled = useInstance().data?.ask_agent_mode !== false
  const editsProjects = (projects ?? []).some((project) => canEdit(project.role))
  const seesHealth = isAdmin || editsProjects
  const seesHealthHere =
    isAdmin ||
    (scope.kind === 'project' && canEdit(projects?.find((p) => p.id === scope.project.id)?.role))

  const [draft, setDraft] = useState('')
  const [sourcesOnly, setSourcesOnly] = useState(false)
  // Agent mode is on by default where it can answer; the switch goes back to answer mode.
  const [agentOn, setAgentOn] = useState(true)
  // Whether the chat model of a workspace accepts tools, as the latest answer there told.
  const [learned, setLearned] = useState<Record<string, boolean>>({})
  // Admins know it before asking, from the workspace's models.
  const chatSlot = useModels(workspace.id, isAdminRole(workspace.role)).data?.find(
    (slot) => slot.slot === 'chat',
  )
  const chatTools = learned[workspace.id] ?? (chatSlot ? chatSlot.tools : undefined)
  // The conversations column: open beside the thread on wide screens unless hidden, on demand below.
  const [listChoice, setListChoice] = useState<boolean | null>(null)
  const [privacyOpen, setPrivacyOpen] = useState(false)
  const [scopeOpen, setScopeOpen] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  // Saved turns keep the key and the searched query of their live turn: no remount, no jump.
  const [kept, setKept] = useState<Record<string, { key: string; query: string | null }>>({})
  const inputRef = useRef<HTMLTextAreaElement>(null)
  // The thread scrolls with the sheet; the composer stays pinned to its bottom edge.
  const { scrollElement: scroller, panelMode } = useShell()
  const scrollerRef = useRef(scroller)
  useLayoutEffect(() => {
    scrollerRef.current = scroller
  })
  const ownNavigation = useRef(false)
  // Where the sheet was scrolled when an answer opened its new conversation.
  const keptScroll = useRef<number | null>(null)

  const focusComposer = useCallback((select = false) => {
    requestAnimationFrame(() => {
      const input = inputRef.current
      if (!input || document.querySelector('[role="dialog"][data-state="open"]')) return
      // The composer is pinned in view: focusing it must never scroll the sheet or the frame.
      input.focus({ preventScroll: true })
      if (select) input.select()
    })
  }, [])

  const onResult = (turn: AskTurn, live: LiveTurn, request: AskRequest) => {
    setKept((current) => ({ ...current, [turn.id]: { key: live.key, query: live.query } }))
    const tools = learnedTools(scope, request, turn)
    if (tools !== undefined) setLearned((current) => ({ ...current, [workspace.id]: tools }))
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
      keptScroll.current = scrollerRef.current?.scrollTop ?? null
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

  // Follows the answer while it is written, unless the person scrolled up to read.
  const savedTurns = conversationId ? (conversation.data?.turns.length ?? 0) : 0
  const followingRef = useFollowAnswer(
    scroller,
    `${savedTurns}:${live.live?.phase ?? ''}:${live.live?.sources?.length ?? -1}:${live.live?.text.length ?? 0}`,
  )

  // A conversation of another workspace opens there, where its sources and scope belong.
  const elsewhere = workspaces.find(
    (item) => item.id === conversation.data?.workspace_id && item.id !== workspace.id,
  )
  useEffect(() => {
    if (elsewhere && conversationId) {
      void navigate(askPaths.conversation(elsewhere.slug, conversationId), { replace: true })
    }
  }, [elsewhere, conversationId, navigate])

  // Opening another conversation leaves the one being answered, and shows its newest answer.
  // A new page starts at the top of the sheet (the shell scrolls it there before this runs):
  // the conversation an answer just created keeps the place it was read at instead.
  useEffect(() => {
    const element = scrollerRef.current
    if (ownNavigation.current) {
      ownNavigation.current = false
      if (element && keptScroll.current !== null) element.scrollTo({ top: keptScroll.current })
      keptScroll.current = null
      return
    }
    reset()
    followingRef.current = true
    element?.scrollTo({ top: element.scrollHeight })
  }, [conversationId, reset, followingRef])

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
    followingRef.current = true
    setDraft('')
    setAnnouncement(t('live.asking'))
    void live.ask({
      question,
      mode: requestMode(sourcesOnly, agentOn, agentUnavailable(target, chatTools, agentEnabled)),
      // A conversation keeps its own scope: only new ones say where to search.
      ...(fresh ? scopeRequest(target, workspace) : { conversation_id: conversationId }),
    })
  }

  // ⌘/ changes where to search; in a conversation, where it is fixed, the token says why.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!isScopeShortcut(event)) return
      event.preventDefault()
      if (conversationId) document.getElementById(SCOPE_ID)?.focus()
      else setScopeOpen(true)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [conversationId])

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
    steps: turn.steps,
    proposals: turn.proposals,
  }))
  if (live.live) views.push({ ...live.live, turn: null })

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
    if (panelMode !== 'docked') setListChoice(false)
    setDraft('')
    // Outside a transition: the composer that takes the keyboard is the new one.
    void navigate(`${paths.ask(workspace.slug)}?${scopeParams(new URLSearchParams(), scope)}`, {
      flushSync: true,
    })
    focusComposer()
  }

  const context: TurnContext = {
    conversationId: conversationId ?? null,
    canWiden: scope.kind !== 'all',
    isAdmin,
    seesHealth: seesHealthHere,
    logs: logsUnanswered(scope, preferences?.log_questions),
    answerActions:
      scope.kind === 'all'
        ? null
        : {
            workspaceId: workspace.id,
            projectId: scope.kind === 'project' ? scope.project.id : defaultProject?.id,
          },
    onAskAgain: (question) => ask(question),
    onRephrase: (question) => {
      setDraft(question)
      focusComposer(true)
    },
    onWiden: (question) => ask(question, { scope: { kind: 'all' }, fresh: true }),
    onOpenSource: openSource,
  }

  const lastQuestion = views.at(-1)?.question
  const answers = views.length > 0
  const notFound = conversationId && conversation.isError && isApiError(conversation.error, 404)

  const list = (
    <Conversations
      currentId={conversationId}
      onDeletedCurrent={startNew}
      onPrivacy={() => {
        if (panelMode !== 'docked') setListChoice(false)
        setPrivacyOpen(true)
      }}
      seesHealth={seesHealth}
      onClose={() => setListChoice(false)}
    />
  )

  // A person with no saved questions has nothing to see there yet.
  const saved = useConversations()
  const nothingSaved = saved.isSuccess && saved.data.items.length === 0
  const listOpen = (listChoice ?? (panelMode === 'docked' && !nothingSaved)) && !panelItem

  return (
    <ToolPage mode="scroll" className="[overflow-anchor:none]">
      <TopBarSlot slot="actions">
        <Tooltip content={t('list.new')} shortcut={`${modKeyLabel()}J`}>
          <Button variant="ghost" size="sm" onClick={startNew}>
            <SquarePen aria-hidden />
            <span className="max-sm:sr-only">{t('list.new')}</span>
          </Button>
        </Tooltip>
        {listOpen ? null : (
          <Button variant="ghost" size="sm" onClick={() => setListChoice(true)}>
            <PanelRight aria-hidden />
            <span className="max-sm:sr-only">{t('list.show')}</span>
          </Button>
        )}
      </TopBarSlot>

      <div className="mx-auto w-full max-w-[calc(var(--measure)+4rem)] flex-1 px-4 pt-5 pb-10 sm:px-8 sm:pt-6">
        <ServiceNotice kind="model.ask" workspace={workspace} className="mb-6" />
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
          <Thread views={views} context={context} />
        ) : (
          <Welcome
            projectId={scope.kind === 'project' ? scope.project.id : defaultProject?.id}
            onAsk={(question) => ask(question)}
          />
        )}
      </div>

      {/* Pinned to the bottom of the sheet: the thread scrolls under the glass and fades out
          under the hints, so that they never sit on top of the text. */}
      <div className="sticky bottom-0 z-(--z-bar) bg-linear-to-t from-surface from-40% to-transparent px-2 pt-6 pb-2 sm:px-8 sm:pb-3">
        <div className="mx-auto w-full max-w-[calc(var(--measure)+var(--space-6))]">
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
                open={scopeOpen}
                onOpenChange={setScopeOpen}
                onChange={(next) => {
                  setParams(scopeParams(params, next), { replace: true })
                  focusComposer()
                }}
              />
            }
            hints={
              <>
                {answers ? (
                  <>
                    <KeyHint keys={['J', 'K']}>{t('composer.hintMove')}</KeyHint>
                    <KeyHint keys={['1', <span key="to">–</span>, '9']}>
                      {t('composer.hintSource')}
                    </KeyHint>
                    <KeyHint keys={['C']}>{t('composer.hintCopy')}</KeyHint>
                  </>
                ) : null}
                <KeyHint keys={[modKeyLabel().trim(), '/']}>{t('composer.hintScope')}</KeyHint>
              </>
            }
            onLeave={answers ? () => focusAnswer(views.at(-1)!.key) : undefined}
            note={!answers || sourcesOnly}
            agent={{
              on: agentOn,
              onChange: setAgentOn,
              unavailable: agentUnavailable(scope, chatTools, agentEnabled),
              explain: !answers,
              settingsHref: isAdmin ? paths.settings(workspace.slug, 'models') : undefined,
            }}
          />
        </div>
      </div>

      <DockedPanel
        label={t('list.title')}
        open={listOpen}
        onOpenChange={(open) => setListChoice(open)}
        className="overflow-hidden"
      >
        {list}
      </DockedPanel>

      {/* A source opens beside the answer, in place of the conversations. */}
      <DockedPanel
        label={t('sources.panel')}
        open={Boolean(panelItem) && !narrow}
        onOpenChange={(open) => {
          if (!open) closePanel()
        }}
      >
        {panelItem ? (
          <MemoryDetail
            key={panelItem}
            itemId={panelItem}
            variant="panel"
            hrefFor={(itemId) => paths.memory(workspace.slug, itemId)}
            onClose={closePanel}
          />
        ) : null}
      </DockedPanel>

      <PrivacyDialog open={privacyOpen} onOpenChange={setPrivacyOpen} />
      <div aria-live="polite" className="sr-only">
        {announcement}
      </div>
    </ToolPage>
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

/** A new question: what Ask Syna does, and a few places to start. */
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
    </div>
  )
}
