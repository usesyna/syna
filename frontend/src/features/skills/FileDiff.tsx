import { ChevronDown, MessageSquare, TriangleAlert } from 'lucide-react'
import { Fragment, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { iconSm, iconXs } from '@/components/ui/icon'
import { Textarea } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import type { SkillComment, SkillFileChange } from './api'
import { parseDiff } from './diff'
import { FileGlyph, runs, usePersonName } from './parts'

interface Commenting {
  comments: SkillComment[]
  /** The revision on show: comments left on an earlier one sit with the file, marked as such. */
  revision?: number
  /** Null while the caller cannot comment (the proposal is closed). */
  onComment: ((line: number | null, body: string) => Promise<unknown>) | null
  onDelete?: (comment: SkillComment) => void
  myId?: string
}

/**
 * A changed file of a skill as a unified diff: both line numbers, what was
 * added and removed, and the lines left out between changes. A script carries
 * the coral mark of code that will run and what it seems to touch.
 */
export function FileDiff({
  change,
  aside,
  commenting,
  defaultOpen = true,
  id,
}: {
  change: SkillFileChange
  aside?: ReactNode
  commenting?: Commenting
  defaultOpen?: boolean
  id?: string
}) {
  const { t } = useTranslation('skills')
  const [open, setOpen] = useState(defaultOpen)
  const [writing, setWriting] = useState<number | null | undefined>(undefined)
  const rows = useMemo(() => parseDiff(change.diff), [change.diff])
  const byLine = useMemo(() => {
    const map = new Map<number | null, SkillComment[]>()
    const revision = commenting?.revision
    for (const comment of commenting?.comments ?? []) {
      const line = revision === undefined || comment.revision === revision ? comment.line : null
      map.set(line ?? null, [...(map.get(line ?? null) ?? []), comment])
    }
    return map
  }, [commenting?.comments, commenting?.revision])
  const hintLines = new Set(change.hints.map((hint) => hint.line))
  const running = runs(change)
  const oldSide = change.status === 'removed'

  return (
    <section
      id={id}
      aria-label={change.path}
      className={cn(
        'overflow-hidden rounded-md border bg-surface',
        running
          ? 'border-[color-mix(in_srgb,var(--color-accent)_45%,var(--color-border))]'
          : 'border-border',
      )}
    >
      <header className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-border bg-subtle px-2 py-1.5">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="flex min-w-0 flex-1 items-center gap-2 rounded-xs px-1 py-1 text-left focus-visible:shadow-focus focus-visible:outline-none"
        >
          <ChevronDown
            aria-hidden
            className={cn(
              iconSm,
              'shrink-0 text-fg-subtle transition-transform',
              !open && '-rotate-90',
            )}
          />
          <FileGlyph script={running} />
          <span className="min-w-0 truncate font-mono text-sm font-semibold">{change.path}</span>
          <span className="shrink-0 text-xs text-fg-subtle">
            {t(`file.status.${change.status}`)}
          </span>
          {running ? (
            <span className="shrink-0 text-xs font-semibold text-accent-text">
              {t('file.runs')}
            </span>
          ) : null}
        </button>
        {change.binary ? null : (
          <span className="text-xs tabular-nums">
            <span className="text-success-text">+{change.added}</span>{' '}
            <span className="text-danger-text">−{change.removed}</span>
          </span>
        )}
        {aside}
      </header>
      {open ? (
        <>
          {running ? <Hints change={change} /> : null}
          {commenting ? (
            <FileComments
              comments={byLine.get(null) ?? []}
              commenting={commenting}
              writing={writing === null}
              onWrite={(on) => setWriting(on ? null : undefined)}
            />
          ) : null}
          {change.binary ? (
            <div className="grid gap-2 px-3 py-2 text-sm text-fg-muted">
              <p>
                {t('file.image', {
                  kb: Math.max(1, Math.round((change.size ?? change.old_size ?? 0) / 1024)),
                })}
              </p>
              <div className="flex flex-wrap gap-4">
                {change.old_image ? (
                  <figure className="grid gap-1">
                    <img
                      src={change.old_image}
                      alt={change.path}
                      className="max-h-40 max-w-40 rounded-xs border border-border bg-subtle object-contain"
                    />
                    <figcaption className="text-xs text-fg-subtle">{t('file.before')}</figcaption>
                  </figure>
                ) : null}
                {change.image ? (
                  <figure className="grid gap-1">
                    <img
                      src={change.image}
                      alt={change.path}
                      className="max-h-40 max-w-40 rounded-xs border border-border bg-subtle object-contain"
                    />
                    <figcaption className="text-xs text-fg-subtle">{t('file.after')}</figcaption>
                  </figure>
                ) : null}
              </div>
            </div>
          ) : (
            <table className="w-full border-collapse font-mono text-[0.8125rem] leading-[1.6]">
              <tbody>
                {rows.map((row, index) => {
                  if (row.kind === 'gap') {
                    return (
                      <tr key={`gap-${index}`} className="bg-subtle text-fg-subtle">
                        <td colSpan={4} className="px-3 py-1 font-sans text-xs">
                          {t('file.unchanged', { count: row.lines })}
                        </td>
                      </tr>
                    )
                  }
                  // A removed file has only its old lines: comments are placed on those.
                  const line = oldSide ? row.old : row.new
                  const comments = line !== null ? (byLine.get(line) ?? []) : []
                  const canComment = Boolean(commenting?.onComment) && line !== null
                  const number = (side: number | null, commentable: boolean) => (
                    <td className="w-10 px-2 text-right align-top text-fg-subtle tabular-nums select-none max-sm:w-8">
                      {commentable && canComment ? (
                        <button
                          type="button"
                          onClick={() => setWriting(line)}
                          aria-label={t('review.commentLine', { line })}
                          className={cn(
                            'w-full text-right hover:text-fg focus-visible:shadow-focus focus-visible:outline-none',
                            line !== null &&
                              hintLines.has(line) &&
                              'font-semibold text-accent-text',
                          )}
                        >
                          {side}
                        </button>
                      ) : (
                        <span
                          className={cn(
                            commentable &&
                              line !== null &&
                              hintLines.has(line) &&
                              'font-semibold text-accent-text',
                          )}
                        >
                          {side ?? ''}
                        </span>
                      )}
                    </td>
                  )
                  return (
                    <Fragment key={index}>
                      <tr
                        className={cn(
                          row.kind === 'add' && 'bg-success-soft',
                          row.kind === 'del' && 'bg-danger-soft',
                        )}
                      >
                        {number(row.old, oldSide)}
                        {number(row.new, !oldSide)}
                        <td
                          aria-hidden
                          className={cn(
                            'w-4 align-top select-none',
                            row.kind === 'add' && 'text-success-text',
                            row.kind === 'del' && 'text-danger-text',
                          )}
                        >
                          {row.kind === 'add' ? '+' : row.kind === 'del' ? '−' : ''}
                        </td>
                        <td className="pr-3 align-top whitespace-pre-wrap wrap-anywhere">
                          <span className="sr-only">
                            {row.kind === 'add'
                              ? t('file.added')
                              : row.kind === 'del'
                                ? t('file.removed')
                                : ''}
                          </span>
                          {row.text || ' '}
                        </td>
                      </tr>
                      {commenting && line !== null && (comments.length > 0 || writing === line) ? (
                        <tr>
                          <td
                            colSpan={4}
                            className="border-y border-border bg-surface px-3 py-2 font-sans"
                          >
                            <CommentThread
                              comments={comments}
                              commenting={commenting}
                              composing={writing === line}
                              onCompose={(on) => setWriting(on ? line : undefined)}
                              line={line}
                            />
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          )}
        </>
      ) : null}
    </section>
  )
}

/**
 * Comments on files the revision on show no longer changes: an earlier revision
 * touched them, so they stay readable here instead of disappearing.
 */
export function LooseComments({
  comments,
  commenting,
}: {
  comments: SkillComment[]
  commenting: Commenting
}) {
  const { t } = useTranslation('skills')
  if (!comments.length) return null
  const paths = [...new Set(comments.map((comment) => comment.path))]
  return (
    <section
      aria-label={t('review.looseComments')}
      className="mt-4 rounded-md border border-border bg-surface px-3 py-2"
    >
      <h3 className="text-xs font-semibold text-fg-subtle">{t('review.looseComments')}</h3>
      {paths.map((path) => (
        <div key={path} className="mt-2 grid gap-1">
          <p className="font-mono text-xs text-fg-muted">{path}</p>
          <CommentThread
            comments={comments.filter((comment) => comment.path === path)}
            commenting={commenting}
            composing={false}
            onCompose={() => undefined}
            line={null}
          />
        </div>
      ))}
    </section>
  )
}

function Hints({ change }: { change: SkillFileChange }) {
  const { t } = useTranslation('skills')
  const kinds = (['files', 'network', 'programs'] as const).map((kind) => ({
    kind,
    hints: change.hints.filter((hint) => hint.kind === kind),
  }))
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border px-3 py-2 text-xs">
      <span className="font-semibold text-fg-muted">{t('hints.lead')}</span>
      {kinds.map(({ kind, hints }) => (
        <span
          key={kind}
          className={cn(
            'inline-flex items-center gap-1',
            hints.length ? 'font-semibold text-accent-text' : 'text-fg-subtle',
          )}
          title={hints
            .map((hint) => t('hints.at', { line: hint.line, match: hint.match }))
            .join('\n')}
        >
          {hints.length ? <TriangleAlert aria-hidden className={iconXs} /> : null}
          {t(`hints.${kind}.${hints.length ? 'yes' : 'no'}`)}
          {hints.length ? (
            <span className="font-normal text-fg-subtle">
              {t('hints.lines', { lines: hints.map((hint) => hint.line).join(', ') })}
            </span>
          ) : null}
        </span>
      ))}
    </div>
  )
}

function FileComments({
  comments,
  commenting,
  writing,
  onWrite,
}: {
  comments: SkillComment[]
  commenting: Commenting
  writing: boolean
  onWrite: (on: boolean) => void
}) {
  const { t } = useTranslation('skills')
  if (!comments.length && !writing && !commenting.onComment) return null
  return (
    <div className="border-b border-border px-3 py-2">
      {comments.length || writing ? (
        <CommentThread
          comments={comments}
          commenting={commenting}
          composing={writing}
          onCompose={onWrite}
          line={null}
        />
      ) : (
        <Button variant="ghost" size="xs" onClick={() => onWrite(true)}>
          <MessageSquare aria-hidden />
          {t('review.commentFile')}
        </Button>
      )}
    </div>
  )
}

function CommentThread({
  comments,
  commenting,
  composing,
  onCompose,
  line,
}: {
  comments: SkillComment[]
  commenting: Commenting
  composing: boolean
  onCompose: (on: boolean) => void
  line: number | null
}) {
  const { t, i18n } = useTranslation('skills')
  const name = usePersonName()
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  return (
    <div className="grid gap-2 text-sm">
      {comments.map((comment) => (
        <div key={comment.id} className="grid gap-0.5">
          <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-fg-subtle">
            <span className="font-semibold text-fg">{name(comment.author)}</span>
            <time dateTime={comment.created_at}>
              {new Date(comment.created_at).toLocaleString(i18n.resolvedLanguage, {
                dateStyle: 'medium',
                timeStyle: 'short',
              })}
            </time>
            {commenting.revision !== undefined && comment.revision !== commenting.revision ? (
              <span>
                {comment.line === null
                  ? t('review.earlierFile', { revision: comment.revision })
                  : t('review.earlierLine', { line: comment.line, revision: comment.revision })}
              </span>
            ) : null}
            {comment.author?.user_id === commenting.myId && commenting.onDelete ? (
              <button
                type="button"
                className="ml-auto text-fg-subtle underline-offset-2 hover:text-danger-text hover:underline"
                onClick={() => commenting.onDelete?.(comment)}
              >
                {t('review.deleteComment')}
              </button>
            ) : null}
          </div>
          <p className="whitespace-pre-wrap wrap-anywhere text-fg">{comment.body}</p>
        </div>
      ))}
      {composing && commenting.onComment ? (
        <form
          className="grid gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            if (!text.trim()) return
            setSending(true)
            void commenting.onComment!(line, text.trim())
              .then(() => {
                setText('')
                onCompose(false)
              })
              .catch(() => undefined)
              .finally(() => setSending(false))
          }}
        >
          <Textarea
            autoFocus
            rows={2}
            value={text}
            aria-label={line === null ? t('review.commentFile') : t('review.commentLine', { line })}
            placeholder={t('review.commentPlaceholder')}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') onCompose(false)
              if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
                event.currentTarget.form?.requestSubmit()
              }
            }}
          />
          <div className="flex gap-2">
            <Button type="submit" size="sm" variant="primary" loading={sending}>
              {t('review.sendComment')}
            </Button>
            <Button type="button" size="sm" onClick={() => onCompose(false)}>
              {t('actions.cancel')}
            </Button>
          </div>
        </form>
      ) : null}
    </div>
  )
}
