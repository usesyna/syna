import { useQueryClient } from '@tanstack/react-query'
import {
  CircleCheck,
  EyeOff,
  FilePen,
  FilePlus2,
  Lightbulb,
  MessageSquare,
  Rows3,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode, Ref } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects } from '@/api/hooks'
import { LevelTag, levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Input, Select } from '@/components/ui/Input'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { Spinner } from '@/components/ui/Spinner'
import { iconSm } from '@/components/ui/icon'
import { canEdit } from '@/features/pages/roles'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { storeProposal, useApplyProposal, useDiscardProposal } from './api'
import type { AskProposal, ProposalEdits, ProposalPreview } from './api'
import {
  diffHunks,
  draftOf,
  editsOf,
  firstLines,
  lineDiff,
  proposalState,
  proposedRows,
  proposedText,
  resultLink,
  updatedMarkdown,
  withEdits,
} from './proposals'
import type { ProposalDraft } from './proposals'

type Notice = { kind: 'stale' } | { kind: 'error'; message: string }

// A proposal the person just asked for: its row takes the keyboard when it is shown.
let focusOnShow: string | null = null

/** Moves the keyboard to a proposal's row as soon as it is shown. */
export function focusProposalWhenShown(id: string) {
  const row = document.querySelector<HTMLElement>(`[data-proposal="${id}"]`)
  if (row) row.focus()
  else focusOnShow = id
}

const ICONS: Record<string, typeof FilePlus2> = {
  update_page: FilePen,
  update_row: FilePen,
  add_fact: Lightbulb,
  create_rows: Rows3,
  post_message: MessageSquare,
}

const KNOWN_TOOLS = [
  'create_page',
  'update_page',
  'add_fact',
  'create_note',
  'create_rows',
  'update_row',
  'create_whiteboard',
  'add_whiteboard_elements',
  'add_whiteboard_diagram',
  'post_message',
  'trash_page',
  'trash_rows',
  'trash_whiteboard',
]

/**
 * A change the assistant proposed, or an answer turned into a page, a task or a fact: one
 * compact row saying what, where, at which level and for how many readers, with Discard and
 * Confirm (⌘↵ from inside the row). It opens on a preview of exactly what is written, where
 * the project, the level (never below what it was made from) and the title can be changed.
 * Nothing is written until it is confirmed.
 */
export function ProposalCard({
  proposal,
  locked = false,
}: {
  proposal: AskProposal
  /** While its answer is still written: it can be read, not decided. */
  locked?: boolean
}) {
  const { t } = useTranslation('ask')
  const queryClient = useQueryClient()
  const apply = useApplyProposal()
  const discard = useDiscardProposal()
  const [open, setOpen] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)
  const [draft, setDraft] = useState<ProposalDraft>(() => draftOf(proposal))
  const [announcement, setAnnouncement] = useState('')
  const rowRef = useRef<HTMLDivElement>(null)
  const previewId = useId()
  const titleId = useId()

  const state = apply.isPending ? 'applying' : proposalState(proposal)
  const pending = state === 'pending'
  const preview = proposal.preview

  // A decided proposal takes the keyboard to what replaced its buttons.
  const decided = useRef(false)
  useEffect(() => {
    if (decided.current && !pending && state !== 'applying') {
      decided.current = false
      const link = rowRef.current?.querySelector<HTMLElement>('[data-result]')
      ;(link ?? rowRef.current)?.focus()
    }
  }, [pending, state])

  useEffect(() => {
    if (focusOnShow === proposal.id) {
      focusOnShow = null
      rowRef.current?.focus()
    }
  }, [proposal.id])

  const store = (next: AskProposal) => storeProposal(queryClient, next)

  const refused = (error: unknown, edits: ProposalEdits | null) => {
    if (!isApiError(error)) {
      setNotice({ kind: 'error', message: errorMessage(error) })
      return
    }
    const params = error.params
    switch (error.code) {
      case 'ask.proposal_stale':
        // More people would read it now: the new preview, to look at and confirm again.
        store({ ...withEdits(proposal, edits), preview: params.preview as ProposalPreview })
        setNotice({ kind: 'stale' })
        setOpen(true)
        setAnnouncement(t('proposal.staleTitle'))
        return
      case 'ask.proposal_outdated':
        store({ ...proposal, status: 'stale' })
        break
      case 'ask.proposal_expired':
        store({ ...proposal, status: 'expired' })
        break
      case 'ask.proposal_not_pending':
        store({ ...proposal, status: params.status as AskProposal['status'] })
        break
      case 'ask.proposal_failed':
        store({ ...proposal, status: 'failed', result: { code: params.code } })
        break
      case 'ask.proposal_level_below_floor':
        setNotice({ kind: 'error', message: t('proposal.error.belowFloor') })
        return
      case 'ask.proposal_edit_invalid':
      case 'ask.proposal_edit_refused':
        setNotice({ kind: 'error', message: t('proposal.error.editRefused') })
        return
      default:
        setNotice({ kind: 'error', message: errorMessage(error) })
        return
    }
    decided.current = true
    setNotice(null)
    setAnnouncement(t(`proposal.state.${outcomeOf(error.code)}`))
  }

  const confirm = () => {
    if (!pending || locked || apply.isPending || discard.isPending) return
    const edits = editsOf(proposal, draft)
    setAnnouncement(t('proposal.applying'))
    apply.mutate(
      { proposal, edits },
      {
        onSuccess: () => {
          decided.current = true
          setNotice(null)
          setAnnouncement(t('proposal.state.applied'))
        },
        onError: (error) => refused(error, edits),
      },
    )
  }

  const drop = () => {
    if (!pending || locked || apply.isPending) return
    discard.mutate(proposal, {
      onSuccess: () => {
        decided.current = true
        setNotice(null)
        setAnnouncement(t('proposal.state.discarded'))
      },
      onError: (error) => refused(error, null),
    })
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
      event.preventDefault()
      confirm()
    }
  }

  if (proposal.restricted || !preview) {
    return (
      <Row
        ref={rowRef}
        id={proposal.id}
        icon={EyeOff}
        label={t('proposal.label')}
        main={<span className="text-fg-muted">{t('proposal.restricted')}</span>}
        status={<StateText state={state} />}
      />
    )
  }

  const verb = KNOWN_TOOLS.includes(proposal.tool)
    ? t(`proposal.verb.${proposal.tool}` as 'proposal.verb.create_page')
    : proposal.tool
  const title = preview.title ?? preview.target?.title ?? null
  const Icon =
    ICONS[proposal.tool] ??
    (preview.action === 'trash' ? Trash2 : preview.action === 'post' ? MessageSquare : FilePlus2)
  const link = resultLink(proposal)
  const editable = pending && !locked && proposal.editable.length > 0

  return (
    <Row
      ref={rowRef}
      id={proposal.id}
      icon={Icon}
      label={t('proposal.label')}
      labelledBy={titleId}
      onKeyDown={onKeyDown}
      main={
        <>
          <p id={titleId} className="min-w-0 text-fg">
            {verb} {title ? <b className="font-semibold">{title}</b> : null}
          </p>
          <Meta
            preview={preview}
            toggle={
              <button
                type="button"
                aria-expanded={open}
                aria-controls={previewId}
                onClick={() => setOpen(!open)}
                className="cursor-pointer rounded-xs font-semibold text-secondary-text underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
              >
                {open
                  ? t('proposal.hide')
                  : editable
                    ? t('proposal.showAndEdit')
                    : t('proposal.show')}
              </button>
            }
          />
        </>
      }
      status={
        pending ? (
          <>
            <Button
              size="sm"
              variant="secondary"
              disabled={locked}
              loading={discard.isPending}
              onClick={drop}
            >
              {t('proposal.discard')}
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={locked}
              title={locked ? t('proposal.waitAnswer') : undefined}
              aria-keyshortcuts="Meta+Enter Control+Enter"
              onClick={confirm}
            >
              {t('proposal.confirm')}
              <Kbd tone="inverse" className="max-sm:hidden">
                {modKeyLabel().trim()}↵
              </Kbd>
            </Button>
          </>
        ) : state === 'applied' && link ? (
          <span className="inline-flex items-center gap-2 text-xs text-fg-muted">
            <CircleCheck aria-hidden className={cn(iconSm, 'text-success-text')} />
            {t('proposal.state.applied')}
            <ResultLink link={link} />
          </span>
        ) : (
          <StateText state={state} />
        )
      }
      below={
        <>
          {notice ? <NoticeLine notice={notice} preview={preview} /> : null}
          {state === 'stale' ? (
            <p className="text-xs text-fg-muted">{t('proposal.outdatedBody')}</p>
          ) : null}
          {state === 'failed' ? (
            <p className="text-xs text-fg-muted">{t('proposal.failedBody')}</p>
          ) : null}
          {open ? (
            <div id={previewId} className="grid gap-3">
              <PreviewBody proposal={proposal} />
              {editable ? <Editor proposal={proposal} draft={draft} onChange={setDraft} /> : null}
            </div>
          ) : null}
          <p role="status" className="sr-only">
            {announcement}
          </p>
        </>
      }
    />
  )
}

/** What the refusal of a confirmation left the proposal as. */
function outcomeOf(code: string | null): 'stale' | 'expired' | 'failed' | 'discarded' {
  if (code === 'ask.proposal_outdated') return 'stale'
  if (code === 'ask.proposal_expired') return 'expired'
  if (code === 'ask.proposal_failed') return 'failed'
  return 'discarded'
}

interface RowProps {
  ref: Ref<HTMLDivElement>
  id: string
  icon: typeof FilePlus2
  label: string
  labelledBy?: string
  main: ReactNode
  status: ReactNode
  below?: ReactNode
  onKeyDown?: (event: KeyboardEvent) => void
}

/** One compact row: icon, what and where, then the decision; details open under it. */
function Row({ ref, id, icon: Icon, label, labelledBy, main, status, below, onKeyDown }: RowProps) {
  return (
    <div
      ref={ref}
      data-proposal={id}
      role="group"
      aria-label={labelledBy ? undefined : label}
      aria-labelledby={labelledBy}
      aria-roledescription={label}
      tabIndex={-1}
      onKeyDown={onKeyDown}
      className="mt-2.5 grid grid-cols-[1.125rem_minmax(0,1fr)] items-center gap-x-3 gap-y-2 rounded-md bg-subtle px-3 py-2.5 text-sm leading-snug shadow-[inset_0_0_0_1px_var(--color-border-strong)] outline-none focus-visible:shadow-focus sm:grid-cols-[1.125rem_minmax(0,1fr)_auto]"
    >
      <Icon aria-hidden className="size-4.5 self-start text-secondary-text sm:self-center" />
      <div className="min-w-0">{main}</div>
      <div className="col-span-2 flex flex-wrap items-center justify-end gap-1.5 sm:col-span-1">
        {status}
      </div>
      {below ? <div className="col-span-full grid gap-2 empty:hidden">{below}</div> : null}
    </div>
  )
}

/** Where it goes, who will read it and at which level. */
function Meta({ preview, toggle }: { preview: ProposalPreview; toggle: ReactNode }) {
  const { t } = useTranslation('ask')
  const levels = useLevels(preview.workspace.id).data
  const level = preview.level
    ? levels?.find((item) => item.rank === preview.level!.rank)
    : undefined
  const place = [preview.project?.name ?? preview.workspace.name, preview.parent?.name]
    .filter(Boolean)
    .join(' / ')
  return (
    <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-fg-muted">
      {place ? <span>{t('proposal.in', { place })}</span> : null}
      <span>{t('proposal.readers', { count: preview.readers.total })}</span>
      {level ? (
        <LevelTag level={level} plain className="text-xs" />
      ) : preview.level ? (
        <span>{preview.level.name}</span>
      ) : null}
      {toggle}
    </div>
  )
}

function StateText({ state }: { state: AskProposal['status'] }) {
  const { t } = useTranslation('ask')
  if (state === 'applying') {
    return (
      <span className="inline-flex items-center gap-1.5 text-xs text-fg-muted">
        <Spinner />
        {t('proposal.applying')}
      </span>
    )
  }
  if (state === 'pending')
    return <span className="text-xs text-fg-subtle">{t('proposal.state.pending')}</span>
  const warn = state === 'failed' || state === 'stale'
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 text-xs',
        warn ? 'text-warning-text' : 'text-fg-subtle',
      )}
    >
      {warn ? <TriangleAlert aria-hidden className={iconSm} /> : null}
      {state === 'applied' ? (
        <CircleCheck aria-hidden className={cn(iconSm, 'text-success-text')} />
      ) : null}
      {t(`proposal.state.${state}`)}
    </span>
  )
}

function ResultLink({ link }: { link: NonNullable<ReturnType<typeof resultLink>> }) {
  const { t } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  const href =
    link.kind === 'item'
      ? link.href
      : paths.conversation(workspace.slug, link.conversationId, link.messageId)
  return (
    <Link
      data-result
      to={href}
      className="rounded-xs font-semibold text-secondary-text underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
    >
      {t('proposal.open')}
    </Link>
  )
}

function NoticeLine({ notice, preview }: { notice: Notice; preview: ProposalPreview }) {
  const { t } = useTranslation('ask')
  if (notice.kind === 'stale') {
    return (
      <div
        role="alert"
        className="flex gap-2 rounded-sm bg-warning-soft px-2.5 py-2 text-xs text-warning-text"
      >
        <TriangleAlert aria-hidden className={cn(iconSm, 'mt-px shrink-0')} />
        <p>
          <span className="font-semibold">{t('proposal.staleTitle')}</span>{' '}
          {t('proposal.staleBody', { count: preview.readers.total })}
        </p>
      </div>
    )
  }
  return (
    <p role="alert" className="text-xs text-danger-text">
      {notice.message}
    </p>
  )
}

/** Exactly what is written: the new content, the change of a page, or what goes to the trash. */
function PreviewBody({ proposal }: { proposal: AskProposal }) {
  const { t } = useTranslation('ask')
  const preview = proposal.preview!
  if (preview.action === 'trash') {
    const trashed = preview.trashed
    const parts = [
      trashed?.pages ? t('proposal.trashPages', { count: trashed.pages }) : null,
      trashed?.whiteboards ? t('proposal.trashBoards', { count: trashed.whiteboards }) : null,
    ].filter(Boolean)
    const rows = trashed?.rows ?? []
    return (
      <div className="grid gap-1 text-xs text-fg-muted">
        <p>
          {parts.length
            ? t('proposal.trashWith', { list: parts.join(', ') })
            : t('proposal.trashAlone')}
        </p>
        {rows.length ? (
          <ul className="list-disc pl-4">
            {rows.map((row) => (
              <li key={row.id}>{row.name || t('sources.untitled')}</li>
            ))}
          </ul>
        ) : null}
        <p>{t('proposal.trashRestore')}</p>
      </div>
    )
  }
  if (proposal.tool === 'update_page') {
    return <Diff before={preview.current_markdown ?? ''} after={updatedMarkdown(proposal)} />
  }
  const rows = proposal.tool === 'create_rows' ? proposedRows(proposal) : []
  const text = proposedText(proposal)
  if (!text && !rows.length) {
    return <p className="text-xs text-fg-subtle">{t('proposal.noText')}</p>
  }
  const { lines, more } = firstLines(text ?? '')
  return (
    <div className="grid gap-1.5">
      {rows.length > 1 ? (
        <ul className="list-disc pl-4 text-xs text-fg-muted">
          {rows.map((row, index) => (
            <li key={index}>{row || t('sources.untitled')}</li>
          ))}
        </ul>
      ) : null}
      {text ? (
        <pre className="max-h-48 overflow-auto rounded-sm bg-surface px-2.5 py-2 font-mono text-xs leading-relaxed whitespace-pre-wrap text-fg-muted shadow-[inset_0_0_0_1px_var(--color-border)]">
          {lines.join('\n')}
          {more ? '\n…' : ''}
        </pre>
      ) : null}
    </div>
  )
}

/** A simple line diff of the page as it was and as it would be. */
function Diff({ before, after }: { before: string; after: string }) {
  const { t } = useTranslation('ask')
  const rows = diffHunks(lineDiff(before, after))
  if (!rows.some((row) => row.kind === 'added' || row.kind === 'removed')) {
    return <p className="text-xs text-fg-subtle">{t('proposal.noChange')}</p>
  }
  return (
    <div
      role="table"
      aria-label={t('proposal.diff')}
      className="max-h-64 overflow-auto rounded-sm bg-surface py-1 font-mono text-xs leading-relaxed shadow-[inset_0_0_0_1px_var(--color-border)]"
    >
      {rows.map((row, index) =>
        row.kind === 'skipped' ? (
          <div key={index} role="row" className="px-2.5 text-fg-subtle">
            <span role="cell">{t('proposal.unchanged', { count: row.count })}</span>
          </div>
        ) : (
          <div
            key={index}
            role="row"
            className={cn(
              'flex gap-2 px-2.5 whitespace-pre-wrap',
              row.kind === 'added' && 'bg-success-soft text-success-text',
              row.kind === 'removed' && 'bg-danger-soft text-danger-text',
              row.kind === 'same' && 'text-fg-muted',
            )}
          >
            <span aria-hidden className="w-2 shrink-0 select-none">
              {row.kind === 'added' ? '+' : row.kind === 'removed' ? '−' : ' '}
            </span>
            <span role="cell" className="min-w-0">
              <span className="sr-only">
                {row.kind === 'added'
                  ? `${t('proposal.added')}: `
                  : row.kind === 'removed'
                    ? `${t('proposal.removed')}: `
                    : ''}
              </span>
              {row.text || ' '}
            </span>
          </div>
        ),
      )}
    </div>
  )
}

/** The project, level and title, as far as the proposal lets them change. */
function Editor({
  proposal,
  draft,
  onChange,
}: {
  proposal: AskProposal
  draft: ProposalDraft
  onChange: (draft: ProposalDraft) => void
}) {
  const { t } = useTranslation('ask')
  const { t: tCommon } = useTranslation()
  const workspaceId = proposal.preview!.workspace.id
  const projects = (useProjects(workspaceId).data ?? []).filter(
    (project) => canEdit(project.role) || project.id === draft.projectId,
  )
  const floor = proposal.level_floor
  // Never below what it was made from.
  const levels = (useLevels(workspaceId).data ?? []).filter(
    (level) => floor === null || level.rank >= floor,
  )
  const id = useId()
  const fields = proposal.editable
  return (
    // Enter does not confirm a write: only the button, or ⌘↵.
    <form onSubmit={(event) => event.preventDefault()} className="grid gap-2 sm:grid-cols-3">
      {fields.includes('title') ? (
        <label className="grid gap-1 text-xs font-semibold text-fg-muted sm:col-span-3">
          {t('proposal.title')}
          <Input
            id={`${id}-title`}
            value={draft.title}
            maxLength={255}
            onChange={(event) => onChange({ ...draft, title: event.target.value })}
            className="h-(--control-sm) text-sm font-normal"
          />
        </label>
      ) : null}
      {fields.includes('project') ? (
        <label className="grid gap-1 text-xs font-semibold text-fg-muted sm:col-span-2">
          {t('proposal.project')}
          <Select
            value={draft.projectId}
            onChange={(event) => onChange({ ...draft, projectId: event.target.value })}
            className="text-sm font-normal"
          >
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </Select>
        </label>
      ) : null}
      {fields.includes('level') ? (
        <label className="grid gap-1 text-xs font-semibold text-fg-muted">
          {t('proposal.level')}
          <Select
            value={draft.levelRank ?? ''}
            onChange={(event) => onChange({ ...draft, levelRank: Number(event.target.value) })}
            aria-describedby={floor !== null ? `${id}-floor` : undefined}
            className="text-sm font-normal"
          >
            {levels.map((level) => (
              <option key={level.rank} value={level.rank}>
                {levelName(level, tCommon)}
              </option>
            ))}
          </Select>
        </label>
      ) : null}
      {fields.includes('level') && floor !== null ? (
        <p id={`${id}-floor`} className="text-xs text-fg-subtle sm:col-span-3">
          {t('proposal.floor')}
        </p>
      ) : null}
    </form>
  )
}
