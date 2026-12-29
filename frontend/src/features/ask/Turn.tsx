import {
  Copy,
  Info,
  ListChecks,
  RotateCcw,
  SearchX,
  ShieldOff,
  ThumbsDown,
  ThumbsUp,
  Unplug,
  CirclePause,
  CloudOff,
  Layers,
  CircleAlert,
} from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import { Textarea } from '@/components/ui/Input'
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/Popover'
import { Skeleton } from '@/components/ui/Skeleton'
import { iconSm, iconXs } from '@/components/ui/icon'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { AgentSteps } from './AgentSteps'
import { AnswerActions } from './AnswerActions'
import type { AnswerActionsTarget } from './AnswerActions'
import { AnswerText } from './AnswerText'
import { citedNumbers, plainAnswer } from './answer'
import type { AskProposal, AskSource, AskTurn, ShownRows, Vote } from './api'
import { useFeedback } from './api'
import { Disagreements } from './Disagreements'
import { askPaths } from './paths'
import { People } from './People'
import { useSourceTargets } from './sourceLinks'
import { AskLevel, Sources } from './Sources'
import type { StepView } from './steps'
import type { LivePhase } from './useLiveAnswer'

/** A turn as the thread shows it: saved, or still being answered. */
export interface TurnView {
  key: string
  question: string
  /** What was searched, when known and different from the question. */
  query: string | null
  phase: LivePhase | 'done'
  text: string
  sources: AskSource[] | null
  mode: AskTurn['mode']
  turn: AskTurn | null
  /** Agent mode: the tools the assistant called. */
  steps?: StepView[]
  /** The changes proposed in this turn, by the assistant or from the answer's actions. */
  proposals?: AskProposal[]
  /** Asked from a database: the rows this answer showed in its table. */
  shown?: ShownRows | null
}

export interface TurnContext {
  conversationId: string | null
  /** Whether asking of every workspace could widen this question. */
  canWiden: boolean
  isAdmin: boolean
  /** The slug of the workspace asked, when it is not the one in the address. */
  home?: string
  /** Whether this person sees the unanswered questions of this scope. */
  seesHealth: boolean
  /** Whether a question that ends unanswered here is logged. */
  logs: boolean
  /** Where an answer can be saved as a page, a task or a fact; null when it cannot. */
  answerActions: AnswerActionsTarget | null
  onAskAgain: (question: string) => void
  onRephrase: (question: string) => void
  onWiden: (question: string) => void
  onOpenSource: (source: AskSource) => void
  /** Beside a database: puts the rows of an answer in its table again. */
  onShowRows?: (view: ShownRows) => void
}

/** The id of a turn's answer, which the keyboard moves between. */
export const answerId = (key: string) => `${key}-answer`

export function Turn({
  view,
  context,
  position,
  tabbable = false,
  extra,
}: {
  view: TurnView
  context: TurnContext
  /** Where the answer is in the thread, for its accessible name. */
  position: { index: number; count: number }
  /** The one answer of the thread that Tab reaches; the others are reached with J and K. */
  tabbable?: boolean
  /** A further row under the answer, such as a change the answer proposes. */
  extra?: ReactNode
}) {
  const { t } = useTranslation('ask')
  const [active, setActive] = useState<number | null>(null)
  const headingId = `${view.key}-question`
  const outcome = view.turn?.outcome
  const searchedFor =
    view.query && view.query.trim().toLowerCase() !== view.question.trim().toLowerCase()
      ? view.query
      : null

  return (
    <article
      aria-labelledby={headingId}
      data-turn={view.key}
      aria-busy={view.phase === 'searching' || view.phase === 'writing' || undefined}
      className="scroll-mt-6"
    >
      {/* The question: on the right, in a quiet pine block. */}
      <div className="flex flex-col items-end gap-1">
        <h2
          id={headingId}
          className="max-w-4/5 rounded-lg rounded-br-xs bg-secondary-soft px-3 py-2 text-md leading-snug text-pretty wrap-anywhere whitespace-pre-line text-fg max-sm:max-w-11/12"
        >
          {view.question}
        </h2>
        {searchedFor ? (
          <p className="max-w-4/5 truncate text-xs text-fg-subtle max-sm:max-w-11/12">
            {t('turn.searchedFor')} <q className="text-fg-muted">{searchedFor}</q>
          </p>
        ) : null}
        {view.mode === 'sources_only' && outcome !== 'not_covered' ? (
          <p className="inline-flex items-center gap-1.5 text-xs text-fg-subtle">
            <ListChecks aria-hidden className={iconXs} />
            {t('turn.sourcesOnlyAsked')}
          </p>
        ) : null}
      </div>

      {/* The answer: on the left, without a frame; a ring shows the one the keyboard is on. */}
      <div
        id={answerId(view.key)}
        data-answer={view.key}
        role="group"
        aria-label={t('turn.answer', position)}
        aria-keyshortcuts="J K C 1 2 3 4 5 6 7 8 9"
        tabIndex={tabbable ? 0 : -1}
        className="-mx-3 mt-3 scroll-mt-6 scroll-mb-40 rounded-md px-3 py-2 outline-none focus-visible:shadow-focus"
      >
        {view.steps?.length && !view.turn?.withheld ? <AgentSteps steps={view.steps} /> : null}
        <TurnBody
          view={view}
          context={context}
          active={active}
          onActive={setActive}
          proposal={extra}
        />
      </div>
    </article>
  )
}

function TurnBody({
  view,
  context,
  active,
  onActive,
  proposal,
}: {
  view: TurnView
  context: TurnContext
  active: number | null
  onActive: (number: number | null) => void
  proposal?: ReactNode
}) {
  const { t } = useTranslation('ask')
  const sourceMap = new Map(
    (view.sources ?? []).flatMap((source) =>
      source.state === 'available' && source.number !== null ? [[source.number, source]] : [],
    ),
  )
  const answerProps = {
    sources: sourceMap,
    active,
    onActive,
    onOpen: context.onOpenSource,
  }
  const sourcesProps = {
    turnKey: view.key,
    active,
    onActive,
    onOpen: context.onOpenSource,
    unavailable: view.turn?.sources_unavailable,
  }

  if (view.phase === 'searching') {
    return (
      <>
        <Writing label={t('turn.searching')} />
        <SourcesSkeleton />
      </>
    )
  }

  // The same line of sources as a finished answer, so that when it is done nothing
  // below the text moves: the actions arrive at the end of that line.
  if (view.phase === 'writing') {
    const cited = citedNumbers(view.text)
    return (
      <>
        {view.text ? (
          <AnswerText text={view.text} writing {...answerProps} />
        ) : (
          <Writing
            label={
              view.sources?.length
                ? t('turn.reading', { count: view.sources.length })
                : t('turn.searching')
            }
          />
        )}
        {proposal}
        {view.sources?.length ? (
          <Sources
            sources={view.sources}
            cited={cited}
            title={t('sources.reading')}
            passages={view.mode === 'sources_only'}
            {...sourcesProps}
          />
        ) : null}
      </>
    )
  }

  // A stopped answer saved with its conversation reads as stopped too, with what was written.
  const savedStop = view.phase === 'done' && view.turn?.stopped ? view.turn : null
  if (view.phase === 'stopped' || view.phase === 'broken' || savedStop) {
    const stopped = view.phase === 'stopped' || savedStop !== null
    const text = savedStop ? (savedStop.answer ?? '') : view.text
    return (
      <>
        {text ? <AnswerText text={text} className="text-fg-muted" {...answerProps} /> : null}
        {/* What was written stays; one quiet line says what happened and offers to ask again. */}
        <div
          className={cn(
            'flex flex-wrap items-center gap-x-2 gap-y-1.5 text-xs text-fg-subtle',
            text && 'mt-2 border-t border-dashed border-border-strong pt-2',
          )}
        >
          {stopped ? (
            <CirclePause aria-hidden className={cn(iconSm, 'shrink-0')} />
          ) : (
            <CloudOff aria-hidden className={cn(iconSm, 'shrink-0')} />
          )}
          <p className="min-w-0 flex-1">
            <span className="font-semibold text-fg-muted">
              {stopped ? t('stopped.title') : t('broken.title')}.
            </span>{' '}
            {stopped ? (text ? t('stopped.bodyKept') : t('stopped.body')) : t('broken.body')}
          </p>
          <Button size="sm" variant="ghost" onClick={() => context.onAskAgain(view.question)}>
            <RotateCcw aria-hidden />
            {t('actions.askAgain')}
          </Button>
        </div>
        {proposal}
        {savedStop && (savedStop.sources.length > 0 || savedStop.sources_unavailable) ? (
          <Sources sources={savedStop.sources} {...sourcesProps} />
        ) : null}
      </>
    )
  }

  const turn = view.turn!
  if (turn.outcome === 'answered' && turn.withheld) {
    return (
      <>
        <Notice
          icon={ShieldOff}
          title={t('withheld.title')}
          actions={
            <Button size="sm" onClick={() => context.onAskAgain(turn.question)}>
              <RotateCcw aria-hidden />
              {t('actions.askAgain')}
            </Button>
          }
        >
          {t('withheld.body')}
        </Notice>
        {proposal}
        {turn.sources.length > 0 || turn.sources_unavailable ? (
          <Sources sources={turn.sources} defaultOpen {...sourcesProps} />
        ) : null}
      </>
    )
  }

  if (turn.outcome === 'answered') {
    return (
      <>
        <Disagreements
          disagreements={turn.disagreements ?? []}
          sources={sourceMap}
          onOpen={context.onOpenSource}
        />
        <AnswerText text={turn.answer ?? ''} {...answerProps} />
        {proposal}
        <AnswerFooter turn={turn} context={context} {...sourcesProps} />
        <QuietNotes turn={turn} />
      </>
    )
  }

  if (turn.outcome === 'not_covered') {
    return (
      <>
        <NotCovered turn={turn} context={context} />
        {proposal}
        <QuietNotes turn={turn} />
      </>
    )
  }

  if (turn.outcome === 'no_model')
    return <NoModel turn={turn} context={context} proposal={proposal} {...sourcesProps} />

  if (turn.outcome === 'sources_only') {
    return (
      <>
        <p className="text-fg-muted">{t('sourcesOnly.lead')}</p>
        {proposal}
        <Sources sources={turn.sources} passages title={t('sources.passages')} {...sourcesProps} />
        <QuietNotes turn={turn} />
      </>
    )
  }

  if (turn.outcome === 'people') {
    return (
      <>
        <People turn={turn} onAskAgain={context.onAskAgain} onOpen={context.onOpenSource} />
        {proposal}
      </>
    )
  }

  // provider_error
  return (
    <>
      <Notice
        icon={Unplug}
        title={t('providerError.title')}
        actions={
          <>
            <Button size="sm" onClick={() => context.onAskAgain(turn.question)}>
              <RotateCcw aria-hidden />
              {t('actions.tryAgain')}
            </Button>
            {context.isAdmin && !turn.retryable ? <ModelSettingsLink home={context.home} /> : null}
          </>
        }
      >
        {turn.retryable ? t('providerError.retryable') : t('providerError.final')}
      </Notice>
      {proposal}
    </>
  )
}

/**
 * The pause before the first words, on the line where they will appear: the
 * text replaces it without moving anything below.
 */
function Writing({ label }: { label: string }) {
  return (
    <p className="text-md leading-relaxed text-fg-subtle">
      {label}
      <span
        aria-hidden
        className="ml-1 inline-block h-[1em] w-0.5 translate-y-[0.15em] rounded-full bg-secondary motion-safe:animate-pulse"
      />
    </p>
  )
}

/** Where the line of sources will be. */
function SourcesSkeleton() {
  return (
    <div aria-hidden className="mt-2.5 flex h-(--control-xs) items-center gap-3">
      <Skeleton className="w-16" />
      <Skeleton className="w-24" />
    </div>
  )
}

interface NoticeProps {
  icon: typeof Info
  title: ReactNode
  children: ReactNode
  actions?: ReactNode
  className?: string
}

/** An outcome that is not an answer: what happened, and what to do next. */
function Notice({ icon: Icon, title, children, actions, className }: NoticeProps) {
  return (
    <div className={cn('grid grid-cols-[1rem_minmax(0,1fr)] gap-x-2.5', className)}>
      <Icon aria-hidden className="mt-0.5 size-4 text-fg-subtle" />
      <div>
        <p className="leading-snug font-semibold text-fg">{title}</p>
        <div className="mt-0.5 max-w-(--measure) text-sm text-fg-muted">{children}</div>
        {actions ? <div className="mt-2.5 flex flex-wrap gap-1.5">{actions}</div> : null}
      </div>
    </div>
  )
}

/** Quiet explanations: what could not be used, without saying what it was. */
function QuietNotes({ turn }: { turn: AskTurn }) {
  const { t } = useTranslation('ask')
  const fellBack = turn.notice === 'agent_unavailable'
  const disabled = turn.notice === 'agent_disabled'
  const unverified =
    turn.outcome === 'answered' &&
    Boolean(turn.answer) &&
    !turn.withheld &&
    turn.sources.length > 0 &&
    turn.sources.every(
      (source) =>
        source.state === 'available' &&
        source.verification_state != null &&
        source.verification_state !== 'verified',
    )
  if (!turn.ceiling_limited && !turn.workspaces_left_out && !fellBack && !disabled && !unverified)
    return null
  return (
    <div className="mt-3 grid gap-1 text-xs text-fg-subtle">
      {unverified ? (
        <p className="flex gap-1.5 text-warning-text">
          <CircleAlert aria-hidden className={cn(iconXs, 'mt-0.5 shrink-0')} />
          {t('notes.unverified')}
        </p>
      ) : null}
      {fellBack || disabled ? (
        <p className="flex gap-1.5">
          <Info aria-hidden className={cn(iconXs, 'mt-0.5 shrink-0')} />
          {t(disabled ? 'agent.turnedOff' : 'agent.fellBack')}
        </p>
      ) : null}
      {turn.ceiling_limited ? (
        <p className="flex gap-1.5">
          <Info aria-hidden className={cn(iconXs, 'mt-0.5 shrink-0')} />
          {t('notes.ceiling')}
        </p>
      ) : null}
      {turn.workspaces_left_out ? (
        <p className="flex gap-1.5">
          <Info aria-hidden className={cn(iconXs, 'mt-0.5 shrink-0')} />
          {t('notes.leftOut')}
        </p>
      ) : null}
    </div>
  )
}

function NotCovered({ turn, context }: { turn: AskTurn; context: TurnContext }) {
  const { t } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  return (
    <Notice
      icon={SearchX}
      title={t('notCovered.title')}
      actions={
        <>
          <Button size="sm" onClick={() => context.onRephrase(turn.question)}>
            {t('notCovered.rephrase')}
          </Button>
          {context.canWiden ? (
            <Button size="sm" variant="ghost" onClick={() => context.onWiden(turn.question)}>
              <Layers aria-hidden />
              {t('notCovered.widen')}
            </Button>
          ) : null}
        </>
      }
    >
      <p>{t('notCovered.body')}</p>
      {context.logs && context.seesHealth ? (
        <p className="mt-1.5 text-xs text-fg-subtle">
          {t('notCovered.logged')}{' '}
          <Link
            to={askPaths.unanswered(context.home ?? workspace.slug)}
            className="rounded-xs font-semibold text-secondary-text underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
          >
            {t('notCovered.seeList')}
          </Link>
        </p>
      ) : null}
    </Notice>
  )
}

function ModelSettingsLink({ home }: { home?: string }) {
  const { t } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  return (
    <Button asChild size="sm">
      <Link to={paths.settings(home ?? workspace.slug, 'models', 'ws.modelAnswers')}>
        {t('noModel.settings')}
      </Link>
    </Button>
  )
}

function NoModel({
  turn,
  context,
  proposal,
  ...sourcesProps
}: {
  turn: AskTurn
  context: TurnContext
  proposal?: ReactNode
  turnKey: string
  unavailable?: boolean
  active: number | null
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
}) {
  const { t } = useTranslation('ask')
  return (
    <>
      <Notice
        icon={Info}
        title={t('noModel.title')}
        actions={context.isAdmin ? <ModelSettingsLink home={context.home} /> : undefined}
      >
        {t('noModel.body')} {context.isAdmin ? t('noModel.admin') : t('noModel.member')}
      </Notice>
      {proposal}
      <Sources sources={turn.sources} passages title={t('sources.passages')} {...sourcesProps} />
      <QuietNotes turn={turn} />
    </>
  )
}

/** Whether an answer has words to copy: answered, and still shown. */
export function canCopy(turn: AskTurn | null): turn is AskTurn {
  return turn?.outcome === 'answered' && !turn.withheld && !turn.stopped
}

/** Copies an answer as plain text, with its sources listed after it. */
export function useCopyAnswer() {
  const { t } = useTranslation('ask')
  const notify = useToast()
  const { shareLink } = useSourceTargets()
  return async (turn: AskTurn) => {
    const text = plainAnswer(turn.answer ?? '', turn.sources, shareLink, {
      sources: t('sources.title'),
      untitled: t('sources.untitled'),
    })
    try {
      await navigator.clipboard.writeText(text)
      notify({ title: t('copy.done') })
    } catch {
      notify({ tone: 'error', title: t('copy.failed') })
    }
  }
}

/** The sources and processing details, followed by actions on the answer. */
function AnswerFooter({
  turn,
  context,
  ...sourcesProps
}: {
  turn: AskTurn
  context: TurnContext
  turnKey: string
  unavailable?: boolean
  active: number | null
  onActive: (number: number | null) => void
  onOpen: (source: AskSource) => void
}) {
  const { t } = useTranslation('ask')
  const copy = useCopyAnswer()
  const feedback = useFeedback(turn.conversation_id)
  const [asking, setAsking] = useState(false)
  const [reason, setReason] = useState('')
  const [thanks, setThanks] = useState<Vote | null>(null)
  const vote = asking ? 'down' : turn.feedback

  const send = (next: Vote | null, why?: string) => {
    feedback.mutate({ turnId: turn.id, vote: next, reason: why })
    setThanks(next)
  }

  const tools = (
    <div className="flex items-center gap-x-0.5 text-fg-subtle anim-fade">
      {context.answerActions && canCopy(turn) ? (
        <AnswerActions turn={turn} target={context.answerActions} />
      ) : null}
      <IconButton
        size="xs"
        label={t('actions.copy')}
        icon={<Copy aria-hidden className={iconSm} />}
        onClick={() => void copy(turn)}
      />
      <IconButton
        size="xs"
        label={t('actions.helpful')}
        aria-pressed={vote === 'up'}
        icon={<ThumbsUp aria-hidden className={iconSm} />}
        className={vote === 'up' ? 'bg-secondary-soft text-secondary-text' : undefined}
        onClick={() => send(vote === 'up' ? null : 'up')}
      />
      <Popover
        open={asking}
        onOpenChange={(open) => {
          // Closing without a reason still counts the vote.
          if (!open && asking) send('down')
          setAsking(open)
        }}
      >
        <PopoverAnchor asChild>
          <IconButton
            size="xs"
            label={t('actions.notHelpful')}
            aria-pressed={vote === 'down'}
            icon={<ThumbsDown aria-hidden className={iconSm} />}
            className={vote === 'down' ? 'bg-muted text-fg' : undefined}
            onClick={() => {
              if (vote === 'down') send(null)
              else {
                setReason('')
                setAsking(true)
              }
            }}
          />
        </PopoverAnchor>
        <PopoverContent align="end" className="w-80 p-3">
          <form
            onSubmit={(event) => {
              event.preventDefault()
              send('down', reason.trim())
              setAsking(false)
            }}
          >
            <label htmlFor={`${turn.id}-reason`} className="text-sm font-semibold text-fg">
              {t('feedback.reasonLabel')}
            </label>
            <Textarea
              id={`${turn.id}-reason`}
              autoFocus
              rows={3}
              maxLength={500}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder={t('feedback.reasonPlaceholder')}
              className="mt-1.5"
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  event.currentTarget.form?.requestSubmit()
                }
              }}
            />
            <div className="mt-2 flex justify-end gap-2">
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  send('down')
                  setAsking(false)
                }}
              >
                {t('feedback.skip')}
              </Button>
              <Button size="sm" variant="primary" type="submit">
                {t('feedback.send')}
              </Button>
            </div>
          </form>
        </PopoverContent>
      </Popover>
    </div>
  )

  return (
    <>
      <Sources sources={turn.sources} defaultOpen showLevel={false} {...sourcesProps} />
      {turn.model ? <AnswerMetadata turn={turn} /> : null}
      {tools}
      <p role="status" className="mt-1 text-right text-xs text-fg-subtle empty:mt-0">
        {thanks === 'up'
          ? t('feedback.thanksUp')
          : thanks === 'down'
            ? context.logs
              ? t('feedback.thanksDownLogged')
              : t('feedback.thanksDown')
            : null}
      </p>
    </>
  )
}

function AnswerMetadata({ turn }: { turn: AskTurn }) {
  const { t } = useTranslation('ask')
  const label = useWorkspaceLabel()
  const workspace = useWorkspaces().find((item) => item.id === turn.model_workspace_id)
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
      {workspace ? <span>{label(workspace)}</span> : null}
      {workspace?.kind === 'company' && turn.model_level_rank != null ? (
        <AskLevel workspaceId={workspace.id} rank={turn.model_level_rank} />
      ) : null}
      <span className="min-w-0 wrap-anywhere">{t('turn.model', { model: turn.model })}</span>
    </div>
  )
}
