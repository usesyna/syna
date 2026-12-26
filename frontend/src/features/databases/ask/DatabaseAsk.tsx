import { ArrowUp, Square, SquarePen, X } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { isAdminRole } from '@/api/hooks'
import { IconButton } from '@/components/ui/Button'
import { Textarea } from '@/components/ui/Input'
import { MAX_SELECTED_ROWS } from './selection'
import { askKeys, invalidateConversations, useConversation } from '@/features/ask/api'
import type {
  AskRequest,
  AskSource,
  AskTurn,
  ConversationDetail,
  ShownRows,
} from '@/features/ask/api'
import { askPaths } from '@/features/ask/paths'
import { useSourceTargets } from '@/features/ask/sourceLinks'
import { Thread, useFollowAnswer } from '@/features/ask/Thread'
import type { TurnContext, TurnView } from '@/features/ask/Turn'
import { useLiveAnswer } from '@/features/ask/useLiveAnswer'
import type { LiveTurn } from '@/features/ask/useLiveAnswer'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { paths } from '@/lib/paths'
import { cachedRow } from '../api'
import { useDatabaseContext } from '../context'
import { GROUPABLE_TYPES } from '../model/types'
import type { Adhoc, unsavedView } from '../model/viewState'

/**
 * Ask beside a database: questions in plain words about its rows. The answer cites the rows
 * it used, can put a filter, sorts or a grouping in the table (on this screen only), and
 * proposes changes that are confirmed here like anywhere in Ask.
 */
export function DatabaseAsk({
  viewId,
  adhoc,
  unsaved,
  selected,
  onShow,
  onClose,
}: {
  viewId: string
  /** What is changed in the view on this screen and not saved, and as a question takes it. */
  adhoc: Adhoc
  unsaved: ReturnType<typeof unsavedView>
  /** The rows selected in the table: they go with the question. */
  selected: string[]
  onShow: (view: ShownRows, draft?: Adhoc) => void
  onClose: () => void
}) {
  const { t } = useTranslation('databases')
  const { t: tAsk } = useTranslation('ask')
  const { workspace, project, database, openRow } = useDatabaseContext()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const targets = useSourceTargets()
  const [conversationId, setConversationId] = useState<string | undefined>()
  const [draft, setDraft] = useState('')
  const [announcement, setAnnouncement] = useState('')
  // Saved turns keep the key of their live turn: no remount, no jump.
  const [kept, setKept] = useState<Record<string, string>>({})
  const [scroller, setScroller] = useState<HTMLDivElement | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const conversation = useConversation(conversationId)

  const onResult = (turn: AskTurn, live: LiveTurn, request: AskRequest) => {
    setKept((current) => ({ ...current, [turn.id]: live.key }))
    queryClient.setQueryData<ConversationDetail>(
      askKeys.conversation(turn.conversation_id),
      (detail) =>
        detail
          ? detail.turns.some((saved) => saved.id === turn.id)
            ? detail
            : { ...detail, updated_at: turn.created_at, turns: [...detail.turns, turn] }
          : {
              id: turn.conversation_id,
              title: turn.conversation_title ?? turn.question.slice(0, 120),
              workspace_id: request.workspace_id ?? null,
              project_id: request.project_id ?? null,
              created_at: turn.created_at,
              updated_at: turn.created_at,
              turns: [turn],
            },
    )
    void invalidateConversations(queryClient)
    setConversationId(turn.conversation_id)
    setAnnouncement(tAsk('live.answered'))
  }
  const askedWith = useRef<Adhoc>({})
  const live = useLiveAnswer({
    onResult,
    onRestore: setDraft,
    onView: (view) => onShow(view, askedWith.current),
  })

  const ask = (text: string) => {
    const question = text.trim()
    if (!question || live.busy) return
    setDraft('')
    setAnnouncement(tAsk('live.asking'))
    askedWith.current = adhoc
    void live.ask({
      question,
      database: {
        id: database.id,
        view_id: viewId,
        row_ids: selected.slice(0, MAX_SELECTED_ROWS),
        ...(unsaved ? { unsaved } : {}),
      },
      ...(conversationId
        ? { conversation_id: conversationId }
        : { workspace_id: workspace.id, project_id: project.id }),
    })
  }

  const turns = conversationId ? (conversation.data?.turns ?? []) : []
  const views: TurnView[] = turns.map((turn) => ({
    key: kept[turn.id] ?? turn.id,
    question: turn.question,
    query: null,
    phase: 'done',
    text: turn.answer ?? '',
    sources: turn.sources,
    mode: turn.mode,
    turn,
    steps: turn.steps,
    proposals: turn.proposals,
    shown: turn.steps.findLast((step) => step.view)?.view ?? null,
  }))
  if (live.live) views.push({ ...live.live, turn: null })
  useFollowAnswer(
    scroller,
    `${turns.length}:${live.live?.phase ?? ''}:${live.live?.text.length ?? 0}`,
  )

  const openSource = (source: AskSource) => {
    if (source.page_id && cachedRow(queryClient, database.id, source.page_id)) {
      openRow({ id: source.page_id })
      return
    }
    const found = targets.target(source)
    if (found.kind === 'link') void navigate(found.href)
    else if (found.kind === 'panel') void navigate(paths.memory(workspace.slug, found.itemId))
  }
  const context: TurnContext = {
    conversationId: conversationId ?? null,
    canWiden: false,
    isAdmin: isAdminRole(workspace.role),
    home: workspace.slug,
    seesHealth: false,
    logs: false,
    answerActions: null,
    onAskAgain: ask,
    onRephrase: (question) => {
      setDraft(question)
      input.current?.focus()
    },
    onWiden: () => {},
    onOpenSource: openSource,
    onShowRows: (view) => onShow(view),
  }

  const groupable = database.properties.find((prop) => GROUPABLE_TYPES.has(prop.type))
  const starters = [
    ...(selected.length ? [t('ask.starter.selected')] : []),
    t('ask.starter.attention'),
    ...(groupable ? [t('ask.starter.group', { name: groupable.name })] : []),
  ]

  return (
    <DockedPanel
      label={t('ask.title')}
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      className="overflow-y-hidden"
    >
      <header className="flex h-(--topbar-height) shrink-0 items-center gap-1 border-b border-glass-divider pr-2 pl-4">
        <h2 className="mr-auto truncate font-display text-lg font-semibold tracking-heading">
          {t('ask.title')}
        </h2>
        {views.length ? (
          <IconButton
            label={t('ask.new')}
            icon={<SquarePen aria-hidden />}
            onClick={() => {
              live.reset()
              setConversationId(undefined)
              setDraft('')
              input.current?.focus()
            }}
          />
        ) : null}
        <IconButton label={t('ask.close')} icon={<X aria-hidden />} onClick={onClose} />
      </header>
      <div className="flex min-h-0 flex-1 flex-col p-2">
        <div
          ref={setScroller}
          className="paper min-h-0 flex-1 overflow-y-auto rounded-md px-3 py-4 [overflow-anchor:none]"
        >
          {views.length ? (
            <>
              <Thread views={views} context={context} />
              {conversationId ? (
                <Link
                  to={askPaths.conversation(workspace.slug, conversationId)}
                  className="mt-4 inline-block rounded-xs text-xs font-semibold text-fg-muted underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
                >
                  {t('ask.openInAsk')}
                </Link>
              ) : null}
            </>
          ) : (
            <>
              <p className="text-sm leading-relaxed text-fg-muted">{t('ask.intro')}</p>
              <ul className="mt-4 grid divide-y divide-border border-y border-border">
                {starters.map((question) => (
                  <li key={question}>
                    <button
                      type="button"
                      onClick={() => {
                        setDraft(question)
                        input.current?.focus()
                      }}
                      className="w-full cursor-pointer px-1 py-2 text-left text-sm text-fg transition-colors duration-(--duration-fast) hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
                    >
                      {question}
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
        {live.notice ? (
          <p role="alert" className="px-2 pt-2 text-xs text-warning-text">
            {live.notice.kind === 'rate' ? t('ask.rate') : errorMessage(live.notice.error)}
          </p>
        ) : null}
        {selected.length ? (
          <p className="px-2 pt-2 text-xs text-fg-muted">
            {t('ask.selected', { count: Math.min(selected.length, MAX_SELECTED_ROWS) })}
          </p>
        ) : null}
        <form
          className="relative mt-2"
          onSubmit={(event) => {
            event.preventDefault()
            ask(draft)
          }}
        >
          <Textarea
            ref={input}
            autoFocus
            rows={2}
            value={draft}
            maxLength={2000}
            aria-label={t('ask.question')}
            placeholder={t('ask.placeholder')}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
              event.preventDefault()
              ask(draft)
            }}
            className="resize-none pr-11"
          />
          <IconButton
            type={live.busy ? 'button' : 'submit'}
            size="sm"
            className="absolute right-1.5 bottom-1.5"
            label={live.busy ? t('ask.stop') : t('ask.send')}
            icon={live.busy ? <Square aria-hidden /> : <ArrowUp aria-hidden />}
            disabled={live.saving || (!live.busy && !draft.trim())}
            onClick={live.busy ? live.stop : undefined}
          />
        </form>
      </div>
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
    </DockedPanel>
  )
}
