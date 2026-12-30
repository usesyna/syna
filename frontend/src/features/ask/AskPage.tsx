import { useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, MessageSquareOff, PanelLeft, Pencil, SquarePen } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  matchPath,
  useBlocker,
  useLocation,
  useMatch,
  useNavigate,
  useNavigation,
  useSearchParams,
} from 'react-router'
import type { BlockerFunction } from 'react-router'
import { isApiError } from '@/api/client'
import { isAdminRole, useInstance, useProjects } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { Dialog, DialogContent } from '@/components/ui/Dialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { modKeyLabel } from '@/components/ui/Kbd'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { MemoryDetail } from '@/features/memories/MemoryDetail'
import { useModels } from '@/features/settings/api'
import { ServiceNotice } from '@/features/notices/ServiceNotice'
import { canEdit } from '@/features/pages/roles'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { useShell } from '@/features/shell/ShellContext'
import { ToolPage } from '@/features/shell/ToolPage'
import {
  ShellPageContext,
  TopBarSlot,
  useCurrentWorkspace,
  usePageTitle,
  useWorkspaceCrumb,
} from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { usePhone } from '@/lib/layout'
import { ModalLayer } from '@/components/ui/layer'
import { useKept } from '@/lib/useKept'
import {
  askKeys,
  invalidateConversations,
  useClaimIntro,
  useConversation,
  usePreferences,
} from './api'
import type { AskRequest, AskSource, AskTurn, Conversation, ConversationDetail } from './api'
import { Composer, KeyHint, SCOPE_ID, ScopeMenu } from './Composer'
import { Conversations, ConversationTitleInput } from './Conversations'
import { askPaths } from './paths'
import { agentUnavailable, learnedTools, requestMode } from './agentMode'
import { PrivacyDialog } from './PrivacyDialog'
import {
  logsUnanswered,
  SCOPE_PARAMS,
  scopeFromParams,
  scopeOf,
  scopeOfConversation,
  scopeParams,
  ScopePlacesContext,
  scopeRequest,
  useScopePlaces,
} from './scope'
import type { Scope } from './scope'
import { ScopeIcon, useScopeName } from './ScopePicker'
import { ScopeDetails } from './ScopeDetails'
import { isHistoryShortcut, isScopeShortcut, NEW_QUESTION_ID } from './shortcut'
import { useSourceTargets } from './sourceLinks'
import { focusAnswer, Thread, useFollowAnswer } from './Thread'
import type { TurnContext, TurnView } from './Turn'
import { useLiveAnswer } from './useLiveAnswer'
import type { LiveTurn } from './useLiveAnswer'

export function AskPage() {
  const { t } = useTranslation('ask')
  const conversationId = useMatch('/w/:workspace/ask/:conversationId')?.params.conversationId
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id).data
  const places = useScopePlaces()
  const scopeName = useScopeName()
  // The sidebar's view sets where a new question looks: every workspace, or the one it shows.
  const allByDefault = useContext(ShellPageContext)?.allWorkspaces === true
  const [params, setParams] = useSearchParams()
  const { pathname, key: locationKey } = useLocation()
  const destination = useNavigation().location?.pathname ?? pathname
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const preferences = usePreferences().data
  const phone = usePhone()
  const targets = useSourceTargets(places)
  const conversation = useConversation(conversationId)
  usePageTitle(t('title'))

  const addressScope = scopeFromParams(params, places, workspace, allByDefault)
  // Where a new question is being answered, until its conversation has an address: shown,
  // locked, and asked again there, whatever the address says meanwhile. Kept by ID and read
  // again at every render: what the person may do there follows their current membership.
  const [pin, setPin] = useState<ReturnType<typeof scopeRequest> | null>(null)
  const pinned: Scope | null =
    pin === null
      ? null
      : pin.workspace_id
        ? scopeOf(places, pin.workspace_id, pin.project_id)
        : { kind: 'all' }
  // Pinned where the person no longer reads: unavailable, and only asked again there.
  const pinLost = pin !== null && pinned === null
  // Until what the address names is found, its workspace stands in: never every workspace.
  const named = places.workspaces.find(
    (item) => item.slug === params.get('workspace') || item.id === params.get('workspace_id'),
  )
  const fallback: Scope =
    addressScope === null || !allByDefault
      ? { kind: 'workspace', workspace: named ?? workspace }
      : { kind: 'all' }
  const unresolved = addressScope === null
  const scopeLoading = unresolved && places.pending
  const scopeState = conversationId
    ? undefined
    : pinLost
      ? 'unavailable'
      : !pin && unresolved
        ? scopeLoading
          ? 'loading'
          : 'unavailable'
        : undefined
  const saved = conversation.data ? scopeOfConversation(conversation.data, places) : undefined
  // A saved conversation whose workspace or project is not known (yet), or still loading,
  // keeps its own scope: the default is for new questions only, and what depends on it waits.
  const savedUnknown = Boolean(conversationId) && !saved
  // Where the question is asked is not known here: nothing may be told or done of it.
  const scopeUnknown = savedUnknown || pinLost
  const savedWorkspace = places.workspaces.find(
    (item) => item.id === conversation.data?.workspace_id,
  )
  const scope = (conversationId ? saved : pin ? pinned : addressScope) ?? fallback
  const scopeLocked = Boolean(conversationId) || pin !== null
  // The workspace of the address leads the breadcrumb only while the question is asked there.
  useWorkspaceCrumb(!scopeUnknown && scope.kind !== 'all' && scope.workspace.id === workspace.id)
  // The workspace the question is asked in: its models, rules and admins, wherever this page is.
  const home = savedUnknown
    ? (savedWorkspace ?? workspace)
    : scope.kind === 'all'
      ? workspace
      : scope.workspace
  const isAdmin =
    !pinLost && (!savedUnknown || savedWorkspace !== undefined) && isAdminRole(home.role)
  // The instance admin may have turned agent mode off for everyone.
  const agentEnabled = useInstance().data?.ask_agent_mode !== false
  const editsProjects = (projects ?? []).some((project) => canEdit(project.role))
  const seesHealth = isAdminRole(workspace.role) || editsProjects
  const seesHealthHere =
    !scopeUnknown && (isAdmin || (scope.kind === 'project' && canEdit(scope.project.role)))
  // While loading, the locked token names the conversation's workspace; then what is known.
  const savedLoading = savedUnknown && (conversation.isPending || places.pending)
  const tokenScope: Scope | null = !savedUnknown
    ? scope
    : savedLoading && savedWorkspace
      ? { kind: 'workspace', workspace: savedWorkspace }
      : null
  const defaultProject = places.projects.find(
    (project) => project.workspace_id === home.id && project.is_default,
  )

  const [draft, setDraft] = useState('')
  const [sourcesOnly, setSourcesOnly] = useState(false)
  // Agent mode is on by default where it can answer; the switch goes back to answer mode.
  const [agentOn, setAgentOn] = useState(true)
  // Whether the chat model of a workspace accepts tools, as the latest answer there told.
  const [learned, setLearned] = useState<Record<string, boolean>>({})
  // Admins know it before asking, from the workspace's models.
  const models = useModels(home.id, isAdmin).data
  const chatSlot = isAdmin ? models?.find((slot) => slot.slot === 'chat') : undefined
  // What is known of the chat model of the workspace a question goes to; unknown elsewhere,
  // when the server decides.
  const chatTools = (target: Scope) => {
    if (target.kind === 'all') return undefined
    const id = target.workspace.id
    return learned[id] ?? (id === home.id && chatSlot ? chatSlot.tools : undefined)
  }
  // A question asked where the scope is unknown (null) leaves agent mode to the server.
  const agentBlocked = (target: Scope | null) =>
    target === null
      ? agentEnabled
        ? null
        : 'disabled'
      : agentUnavailable(target, chatTools(target), agentEnabled)
  const [historyOpen, setHistoryOpen] = useState(false)
  const historyButton = useRef<HTMLButtonElement>(null)
  const [privacyOpen, setPrivacyOpen] = useState(false)
  const [scopeOpen, setScopeOpen] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  // Saved turns keep the key of their live turn: no remount, no jump.
  const [kept, setKept] = useState<Record<string, string>>({})
  const inputRef = useRef<HTMLTextAreaElement>(null)
  // The thread scrolls with the sheet; the composer stays pinned to its bottom edge.
  const { scrollElement: scroller } = useShell()
  const scrollerRef = useRef(scroller)
  useLayoutEffect(() => {
    scrollerRef.current = scroller
  })
  const ownNavigation = useRef(false)
  // Where the sheet was scrolled when an answer opened its new conversation.
  const keptScroll = useRef<number | null>(null)
  // A question handed while another is answered: it waits, with the scope it names, and the
  // answer being written keeps its own scope and its conversation.
  const held = useRef<string | null>(null)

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
    setKept((current) => ({ ...current, [turn.id]: live.key }))
    // What the answer tells is of the workspace it was asked in, whatever is chosen since.
    const askedIn =
      request.workspace_id ||
      (request.conversation_id ? conversation.data?.workspace_id : undefined) ||
      undefined
    const tools = askedIn ? learnedTools({ kind: 'workspace' }, request, turn) : undefined
    if (askedIn && tools !== undefined) {
      setLearned((current) => ({ ...current, [askedIn]: tools }))
    }
    const id = turn.conversation_id
    queryClient.setQueryData<ConversationDetail>(askKeys.conversation(id), (detail) =>
      detail
        ? detail.turns.some((saved) => saved.id === turn.id)
          ? detail
          : { ...detail, updated_at: turn.created_at, turns: [...detail.turns, turn] }
        : {
            id,
            title: turn.conversation_title ?? turn.question.slice(0, 120),
            workspace_id: request.workspace_id ?? null,
            project_id: request.project_id ?? null,
            created_at: turn.created_at,
            updated_at: turn.created_at,
            turns: [turn],
          },
    )
    void invalidateConversations(queryClient)
    if (id !== conversationId) {
      ownNavigation.current = true
      keptScroll.current = scrollerRef.current?.scrollTop ?? null
      // Outside a transition: the next question must already see the new address.
      void navigate(askPaths.conversation(workspace.slug, id), {
        replace: !conversationId,
        flushSync: true,
      })
    }
    setPin(null)
    setAnnouncement(announce(turn, t))
    focusComposer()
  }

  /** Gives a new question's scope back to the address: asking again goes there. */
  const restoreAddress = (request: ReturnType<typeof scopeRequest>) => {
    const asked = request.workspace_id
      ? scopeOf(places, request.workspace_id, request.project_id)
      : { kind: 'all' as const }
    setParams(
      (current) => {
        if (asked) return scopeParams(current, asked)
        // No longer readable: named by ID, so that the composer says it is unavailable.
        const next = new URLSearchParams(current)
        for (const name of SCOPE_PARAMS) next.delete(name)
        next.set('workspace_id', request.workspace_id!)
        if (request.project_id) next.set('project_id', request.project_id)
        return next
      },
      { replace: true },
    )
  }

  const live = useLiveAnswer({
    onResult,
    onRestore: (question, request) => {
      setDraft(question)
      // Given back where it was asked: the address says so again, and asking again goes there.
      if (!request.conversation_id) restoreAddress(request)
      setPin(null)
      focusComposer()
    },
  })
  const { reset } = live
  // A follow-up is asked in its conversation's scope: lost once that is no longer read.
  const followUpLost = Boolean(conversationId && conversation.data && !saved && !places.pending)
  // Asked of every workspace, the live answer draws on those its sources name: each must
  // still be read. Asked of one, its scope says.
  const askedAll = pin ? !pin.workspace_id : conversation.data?.workspace_id === null
  const sourcesLost =
    askedAll &&
    (live.live?.sources ?? []).some(
      (source) =>
        source.workspace_id !== null &&
        !places.workspaces.some((item) => item.id === source.workspace_id),
    )
  const liveLost = live.live !== null && (pinLost || followUpLost || sourcesLost)

  // Stop following the turn even while a different page is still loading.
  useLayoutEffect(() => {
    if (ownNavigation.current) return
    reset()
    setPin(null)
    // The person went elsewhere: a question waiting for the answer does not follow them.
    held.current = null
  }, [pathname, destination, reset])

  // Access to where the question is answered was lost: what arrived is no longer the person's
  // to read. It is hidden and no longer followed; the question goes back to the composer, and
  // the saved turn is shown only as the server gives it again, checked against their access.
  const lost = liveLost ? live.live : null
  const lostTurn = useRef<string | null>(null)
  useLayoutEffect(() => {
    if (!lost || lostTurn.current === lost.key) return
    lostTurn.current = lost.key
    reset()
    if (pin) restoreAddress(pin)
    setPin(null)
    setDraft((current) => current || lost.question)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lost])

  // Follows the answer while it is written, unless the person scrolled up to read.
  const savedTurns = conversationId ? (conversation.data?.turns.length ?? 0) : 0
  const followingRef = useFollowAnswer(
    scroller,
    `${savedTurns}:${live.live?.phase ?? ''}:${live.live?.sources?.length ?? -1}:${live.live?.text.length ?? 0}`,
  )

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
    followingRef.current = true
    element?.scrollTo({ top: element.scrollHeight })
  }, [conversationId, followingRef])

  const ask = (text: string, options: { scope?: Scope; fresh?: boolean } = {}) => {
    const question = text.trim()
    if (!question || live.busy) return
    const fresh = options.fresh || !conversationId
    if (fresh && !options.scope && ((!pin && unresolved) || pinLost)) return
    if (!fresh && followUpLost) return
    // A fresh question asks where the address says, even from a saved conversation's page;
    // asked again before its conversation has an address, where it was first asked.
    const target = options.scope ?? (fresh ? (pinned ?? addressScope ?? fallback) : scope)
    if (fresh && conversationId) {
      ownNavigation.current = true
      void navigate(`${paths.ask(workspace.slug)}?${scopeParams(new URLSearchParams(), target)}`, {
        flushSync: true,
      })
    }
    if (fresh) setPin(scopeRequest(target))
    followingRef.current = true
    setDraft('')
    setAnnouncement(t('live.asking'))
    void live.ask({
      question,
      mode: requestMode(sourcesOnly, agentOn, agentBlocked(!fresh && savedUnknown ? null : target)),
      // A conversation keeps its own scope: only new ones say where to search.
      ...(fresh ? scopeRequest(target) : { conversation_id: conversationId }),
    })
  }

  // ⌘/ changes where to search; in a conversation, where it is fixed, the token says why.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!isScopeShortcut(event)) return
      event.preventDefault()
      if (scopeLocked) document.getElementById(SCOPE_ID)?.focus()
      else setScopeOpen(true)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [scopeLocked])

  /** The scope the address names, as it names it, whether it is known or not. */
  const namedScope = () => {
    const next = new URLSearchParams()
    for (const name of SCOPE_PARAMS) {
      const value = params.get(name)
      if (value !== null) next.set(name, value)
    }
    return next
  }

  // A question handed over by the command palette or another screen (?q=…).
  const handed = params.get('q')
  const handledHanded = useRef<string | null>(null)
  useEffect(() => {
    if (!handed || scopeLoading) return
    // After mounting has settled, so that a remount does not stop the question.
    const timer = window.setTimeout(() => {
      // Once for each navigation that hands it: the same words may be handed again, elsewhere.
      if (handledHanded.current === locationKey) return
      handledHanded.current = locationKey
      // A new question, never a retry of the last one: it goes where the address says.
      setPin(null)
      if (unresolved && conversationId) {
        // Never into this conversation: a new question keeps the scope named, and waits.
        void navigate(`${paths.ask(workspace.slug)}?${namedScope()}`, { replace: true })
        setDraft(handed)
        return
      }
      const next = new URLSearchParams(params)
      next.delete('q')
      setParams(next, { replace: true })
      if (addressScope === null) setDraft(handed)
      else ask(handed, { fresh: true, scope: addressScope })
    })
    return () => window.clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [handed, locationKey, scopeLoading, unresolved])

  // Handed again once Ask is free: after the answer was saved, refused, stopped or broken.
  useEffect(() => {
    const path = held.current
    if (path === null || live.busy) return
    held.current = null
    void navigate(path)
  }, [live.busy, navigate])

  const turns = conversationId ? (conversation.data?.turns ?? []) : []
  const views: TurnView[] = turns.map((turn) => ({
    key: kept[turn.id] ?? turn.id,
    question: turn.question,
    query: kept[turn.id] ? (turn.query ?? null) : null,
    phase: 'done',
    text: turn.answer ?? '',
    sources: turn.sources,
    mode: turn.mode,
    turn,
    steps: turn.steps,
    proposals: turn.proposals,
  }))
  if (live.live && !liveLost) views.push({ ...live.live, turn: null })

  const openSource = (source: AskSource) => {
    const found = targets.target(source)
    if (found.kind === 'link') void navigate(found.href)
    else if (found.kind === 'panel') {
      if (phone) void navigate(paths.memory(workspace.slug, found.itemId))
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

  const startNew = (keepHistory = false) => {
    reset()
    setPin(null)
    if (!keepHistory) setHistoryOpen(false)
    setDraft('')
    // A new question looks where this one did, or where the address asks, once that is known.
    let next = new URLSearchParams()
    if (!conversationId && unresolved) {
      next = namedScope()
    } else if (savedUnknown && conversation.data) {
      // By ID: the next question waits for it, or says that it is not available.
      const { workspace_id: workspaceId, project_id: projectId } = conversation.data
      if (workspaceId) next.set('workspace_id', workspaceId)
      if (projectId) next.set('project_id', projectId)
    } else {
      next = scopeParams(next, scope)
    }
    // Outside a transition: the composer that takes the keyboard is the new one.
    void navigate(`${paths.ask(workspace.slug)}?${next}`, {
      flushSync: true,
    })
    focusComposer()
  }

  const context: TurnContext = {
    conversationId: conversationId ?? null,
    canWiden: scopeUnknown || scope.kind !== 'all',
    isAdmin,
    home: home.slug,
    seesHealth: seesHealthHere,
    logs: !scopeUnknown && logsUnanswered(scope, preferences?.log_questions),
    answerActions:
      scopeUnknown || scope.kind === 'all'
        ? null
        : {
            workspaceId: home.id,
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
  const listOpen = historyOpen && !panelItem
  const toggleHistory = useCallback(() => {
    if (panelItem) {
      setParams((current) => {
        const next = new URLSearchParams(current)
        next.delete('item')
        return next
      })
      setHistoryOpen(true)
    } else {
      setHistoryOpen((open) => !open)
    }
  }, [panelItem, setParams])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || !isHistoryShortcut(event)) return
      const dialog = document.querySelector('[role="dialog"][data-state="open"]')
      if (dialog && dialog.id !== 'ask-history') return
      event.preventDefault()
      toggleHistory()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [toggleHistory])

  const {
    kept: list,
    place: placeList,
    holds: listHolds,
  } = useKept(
    <ModalLayer modal={phone}>
      <Conversations
        currentId={conversationId}
        onDeletedCurrent={() => startNew(true)}
        onNavigate={phone ? () => setHistoryOpen(false) : undefined}
        onPrivacy={() => {
          if (phone) setHistoryOpen(false)
          setPrivacyOpen(true)
        }}
        seesHealth={seesHealth}
        onClose={() => {
          setHistoryOpen(false)
          if (!phone) historyButton.current?.focus()
        }}
      />
    </ModalLayer>,
    listOpen,
  )
  // Folding, the list would cover what the person is writing: it stays only if they are in it.
  const [wasPhone, setWasPhone] = useState(phone)
  if (phone !== wasPhone) {
    setWasPhone(phone)
    if (phone && !listHolds(document.activeElement)) setHistoryOpen(false)
  }

  return (
    <ScopePlacesContext.Provider value={places}>
      {list}
      <ToolPage mode="scroll" className="[overflow-anchor:none]">
        <TopBarSlot slot="actions">
          <Tooltip content={t('list.title')} shortcut={`${modKeyLabel()}⇧Y`}>
            <Button
              ref={historyButton}
              variant="ghost"
              size="sm"
              aria-expanded={listOpen}
              aria-controls={listOpen ? 'ask-history' : undefined}
              aria-haspopup={phone ? 'dialog' : undefined}
              aria-keyshortcuts="Meta+Shift+Y Control+Shift+Y"
              onClick={toggleHistory}
            >
              <PanelLeft aria-hidden />
              {t('list.title')}
            </Button>
          </Tooltip>
          <Tooltip content={t('list.new')} shortcut={`${modKeyLabel()}J`}>
            <Button
              id={NEW_QUESTION_ID}
              variant="ghost"
              size="sm"
              disabled={Boolean(conversationId && conversation.isPending)}
              onClick={() => startNew()}
            >
              <SquarePen aria-hidden />
              <span className="max-sm:sr-only">{t('list.new')}</span>
            </Button>
          </Tooltip>
        </TopBarSlot>

        <div className="flex flex-1">
          {listOpen && !phone ? (
            <aside
              id="ask-history"
              aria-label={t('list.title')}
              className="sticky top-(--topbar-height) flex h-[calc(var(--screen)-var(--topbar-height)-2*var(--shell-gap))] w-64 shrink-0 self-start overflow-hidden border-r border-border bg-subtle xl:w-72"
            >
              <div ref={placeList} className="contents" />
            </aside>
          ) : null}
          <div className="flex min-w-0 flex-1 flex-col">
            <div className="mx-auto w-full max-w-[calc(var(--measure)+4rem)] flex-1 px-4 pt-5 pb-10 sm:px-8 sm:pt-6">
              <ServiceNotice kind="model.ask" workspace={home} className="mb-6" />
              {notFound ? (
                <EmptyState
                  icon={MessageSquareOff}
                  titleAs="h2"
                  title={t('notFound.title')}
                  description={t('notFound.body')}
                  actions={
                    <Button variant="primary" onClick={() => startNew()}>
                      {t('list.new')}
                    </Button>
                  }
                />
              ) : conversationId && conversation.isError ? (
                <LoadError error={conversation.error} onRetry={() => void conversation.refetch()} />
              ) : (conversationId && conversation.isPending && !live.live) ||
                (handed && !live.busy) ? (
                <ThreadSkeleton />
              ) : views.length || conversation.data ? (
                <>
                  {conversation.data ? (
                    <ConversationHeader
                      key={conversation.data.id}
                      conversation={conversation.data}
                      scope={saved ?? null}
                      place={saved ? scopeName(saved) : null}
                    />
                  ) : null}
                  <Thread views={views} context={context} />
                </>
              ) : (
                <Welcome
                  onPick={(text) => {
                    setDraft(text)
                    focusComposer()
                  }}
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
                  busy={live.busy && !live.saving}
                  saving={live.saving}
                  scopeState={scopeState}
                  onEditLast={lastQuestion ? () => setDraft(lastQuestion) : undefined}
                  sourcesOnly={sourcesOnly}
                  onSourcesOnly={setSourcesOnly}
                  notice={live.notice}
                  onNoticeDone={live.clearNotice}
                  placeholder={views.length ? t('composer.followUp') : t('composer.placeholder')}
                  scope={
                    <ScopeMenu
                      scope={tokenScope ?? scope}
                      places={places}
                      locked={scopeLocked}
                      pending={savedLoading && tokenScope === null}
                      unresolved={scopeState !== undefined || tokenScope === null}
                      open={scopeOpen}
                      onOpenChange={setScopeOpen}
                      onChange={(next) => setParams(scopeParams(params, next), { replace: true })}
                      afterChoose={() => focusComposer()}
                      details={(highlighted) => (
                        <ScopeDetails
                          scope={highlighted}
                          learned={learned}
                          agentEnabled={agentEnabled}
                        />
                      )}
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
                      <KeyHint keys={[modKeyLabel().trim(), '/']}>
                        {t('composer.hintScope')}
                      </KeyHint>
                    </>
                  }
                  onLeave={answers ? () => focusAnswer(views.at(-1)!.key) : undefined}
                  note={!answers || sourcesOnly}
                  savedScope={Boolean(conversationId)}
                  agent={{
                    on: agentOn,
                    onChange: setAgentOn,
                    unavailable: agentBlocked(scopeUnknown ? null : scope),
                    explain: !answers,
                    settingsHref: isAdmin
                      ? paths.settings(home.slug, 'models', 'ws.modelAnswers')
                      : undefined,
                  }}
                />
              </div>
            </div>
          </div>
        </div>

        {phone ? (
          <Dialog open={listOpen} onOpenChange={setHistoryOpen}>
            <DialogContent
              id="ask-history"
              aria-describedby={undefined}
              onInteractOutside={(event) => {
                if (listHolds(event.detail.originalEvent.target)) event.preventDefault()
              }}
              className="top-0 left-0 flex h-dvh max-h-none w-full max-w-none translate-x-0 translate-y-0 flex-col rounded-none pt-(--safe-top) pb-[max(var(--safe-bottom),var(--keyboard))]"
              onCloseAutoFocus={(event) => {
                event.preventDefault()
                if (!privacyOpen) historyButton.current?.focus()
              }}
            >
              <DialogPrimitive.Title className="sr-only">{t('list.title')}</DialogPrimitive.Title>
              <div ref={placeList} className="contents" />
            </DialogContent>
          </Dialog>
        ) : null}

        {/* A source opens beside the answer, in place of the conversations. */}
        <DockedPanel
          label={t('sources.panel')}
          open={Boolean(panelItem)}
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
        <HoldHanded
          busy={live.busy}
          onHold={(path) => {
            // The answer may have ended while the navigation was being stopped.
            if (live.busy) held.current = path
            else void navigate(path)
          }}
        />
        <div aria-live="polite" className="sr-only">
          {announcement}
        </div>
      </ToolPage>
    </ScopePlacesContext.Provider>
  )
}

/** A navigation that hands Ask a question (?q=…), from the command palette or another screen. */
const handsQuestion: BlockerFunction = ({ nextLocation }) =>
  matchPath('/w/:workspace/ask', nextLocation.pathname) !== null &&
  new URLSearchParams(nextLocation.search).has('q')

/**
 * While an answer is written, a question handed to Ask does not leave it: the navigation is
 * held, as it came, with the scope it names, and made once Ask is free.
 */
function HoldHanded({ busy, onHold }: { busy: boolean; onHold: (path: string) => void }) {
  const blocker = useBlocker(busy ? handsQuestion : false)
  useEffect(() => {
    if (blocker.state !== 'blocked') return
    const path = `${blocker.location.pathname}${blocker.location.search}`
    blocker.reset()
    onHold(path)
  }, [blocker, onHold])
  return null
}

/** What a screen reader hears when an answer is ready: the outcome, then the text. */
function announce(turn: AskTurn, t: ReturnType<typeof useTranslation<'ask'>>['t']): string {
  if (turn.outcome === 'answered' && turn.answer) {
    return `${t('live.answered')} ${turn.answer.replace(/\s*\[[\d,\s;]+\]/g, '')}`
  }
  if (turn.outcome === 'not_covered') return t('notCovered.title')
  if (turn.outcome === 'no_model') return t('noModel.title')
  if (turn.outcome === 'sources_only') return t('sourcesOnly.lead')
  if (turn.outcome === 'people') {
    const names = turn.people?.map((person) => person.name).join(', ')
    return names ? `${t('people.lead')} ${names}` : t('people.nobody')
  }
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

function ConversationHeader({
  conversation,
  scope,
  place,
}: {
  conversation: Conversation
  scope: Scope | null
  place: string | null
}) {
  const { t } = useTranslation('ask')
  const [renaming, setRenaming] = useState(false)
  return (
    <header className="mb-6 border-b border-border pb-3">
      <div className="flex items-center gap-2">
        {renaming ? (
          <ConversationTitleInput conversation={conversation} onDone={() => setRenaming(false)} />
        ) : (
          <>
            <h1
              title={conversation.title}
              className="min-w-0 truncate font-display text-xl leading-tight font-semibold tracking-heading"
            >
              {conversation.title}
            </h1>
            <IconButton
              size="sm"
              label={t('list.rename')}
              icon={<Pencil aria-hidden />}
              onClick={() => setRenaming(true)}
            />
          </>
        )}
      </div>
      {place ? (
        <p className="mt-1 flex items-center gap-1.5 text-sm text-fg-muted">
          <ScopeIcon scope={scope} />
          <span className="min-w-0 truncate" title={place}>
            {place}
          </span>
        </p>
      ) : null}
    </header>
  )
}

/** Starter questions fill the draft, so the person can edit them before sending. */
function Welcome({ onPick }: { onPick: (question: string) => void }) {
  const { t } = useTranslation('ask')
  const { mutate, data } = useClaimIntro()
  const claimed = useRef(false)
  useEffect(() => {
    if (claimed.current) return
    claimed.current = true
    mutate()
  }, [mutate])
  const starters = [
    { label: t('welcome.changed'), question: t('welcome.changedQuestion') },
    { label: t('welcome.upcoming'), question: t('welcome.upcomingQuestion') },
    { label: t('welcome.activities'), question: t('welcome.activitiesQuestion') },
  ]
  return (
    <div className="pt-(--space-10) sm:pt-(--space-16)">
      <h1 className="font-display text-3xl leading-tight font-bold tracking-display">
        {data?.show_intro ? t('title') : t('welcome.returning')}
      </h1>
      {data?.show_intro ? (
        <p className="mt-2 max-w-(--measure) text-md leading-relaxed text-fg-muted">
          {t('welcome.what')}
        </p>
      ) : null}
      <ul className="mt-6 grid divide-y divide-border border-y border-border">
        {starters.map(({ label, question }) => (
          <li key={label}>
            <button
              type="button"
              onClick={() => onPick(question)}
              className="group grid w-full cursor-pointer grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 px-2 py-2.5 text-left transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none sm:px-3"
            >
              <span className="min-w-0">
                <span className="block text-xs font-semibold text-fg-muted">{label}</span>
                <span className="block truncate text-sm text-fg" title={question}>
                  {question}
                </span>
              </span>
              <ArrowUpRight aria-hidden className="size-4 text-fg-subtle group-hover:text-fg" />
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
