import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { cn } from '@/lib/cn'
import { useKept } from '@/lib/useKept'
import { anchorElement } from './anchor'
import { RAIL_ARTICLE_CLASS, RAIL_WIDE_ARTICLE_CLASS, useComments } from './CommentsContext'
import { Composer } from './Composer'
import { stackCards } from './layout'
import { ThreadView } from './Thread'

const GAP = 8
const DRAFT = 'draft'
// The floating comment box on narrow screens.
const FLOATING_WIDTH = 352

type Comments = NonNullable<ReturnType<typeof useComments>>

/** The open threads whose passage is in the text: the ones the rail shows. */
function railThreads(comments: Comments) {
  return comments.threads.filter(
    (thread) =>
      thread.status === 'open' &&
      thread.anchored &&
      comments.order.has(thread.id) &&
      !comments.isOrphaned(thread),
  )
}

/**
 * The page column. Centred like any page; while threads sit beside the text it
 * makes room for them on the right, gliding over rather than jumping.
 */
export function CommentsColumn({
  className,
  wide = false,
  children,
}: {
  className: string
  /** A full-width page: the room for the threads is kept, the width is not capped. */
  wide?: boolean
  children: ReactNode
}) {
  const comments = useComments()
  const railShown = Boolean(
    comments?.railMode && (comments.draft || railThreads(comments).length > 0),
  )
  return (
    <article
      data-wide={wide || undefined}
      className={cn(
        'relative transition-[max-width,padding] duration-(--duration-base) ease-out motion-reduce:transition-none',
        className,
        railShown && (wide ? RAIL_WIDE_ARTICLE_CLASS : RAIL_ARTICLE_CLASS),
      )}
    >
      {children}
    </article>
  )
}

/**
 * The threads beside the text they are about, on wide screens: each card as
 * close to its passage as the others allow. On narrow screens only the box of
 * a new comment shows, under its passage; the threads live in the panel.
 */
export function CommentRail() {
  const { t } = useTranslation('comments')
  const comments = useComments()
  const railRef = useRef<HTMLDivElement>(null)
  const [tops, setTops] = useState<Map<string, number>>(() => new Map())
  const [heights, setHeights] = useState<Map<string, number>>(() => new Map())
  const [floating, setFloating] = useState<{ top: number; left: number; width: number } | null>(
    null,
  )

  const editor = comments?.editor ?? null
  const railMode = comments?.railMode ?? false
  const draft = comments?.draft ?? null
  const threads = comments ? railThreads(comments) : []
  const ids = threads.map((thread) => thread.id).join(',')
  const textVersion = comments?.textVersion
  const blockAnchors = comments?.blockAnchors

  const draftId = draft?.id ?? null
  // Bumped when the text or the window changes size: the passages moved.
  const [resized, setResized] = useState(0)

  useLayoutEffect(() => {
    const rail = railRef.current
    const root = editor?.domElement
    if (!rail || !root) return
    const base = rail.getBoundingClientRect()
    const next = new Map<string, number>()
    let box: typeof floating = null
    const wanted = ids ? ids.split(',') : []
    if (draftId) wanted.push(draftId)
    for (const id of wanted) {
      const element = anchorElement(root, id, blockAnchors?.get(id))
      if (!element) continue
      const rect = element.getBoundingClientRect()
      next.set(id === draftId ? DRAFT : id, rect.top - base.top)
      if (id === draftId && !railMode) {
        const width = Math.min(FLOATING_WIDTH, base.width)
        const left = Math.min(Math.max(0, rect.left - base.left), base.width - width)
        box = { top: rect.bottom - base.top + GAP, left, width }
      }
    }
    setFloating(box)
    setTops(next)
  }, [editor, ids, draftId, railMode, textVersion, heights, resized, blockAnchors])

  useEffect(() => {
    const root = editor?.domElement
    if (!root) return
    const bump = () => setResized((value) => value + 1)
    const observer = new ResizeObserver(bump)
    observer.observe(root)
    window.addEventListener('resize', bump)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', bump)
    }
  }, [editor])

  const setHeight = useCallback((id: string, height: number) => {
    setHeights((current) =>
      current.get(id) === height ? current : new Map(current).set(id, height),
    )
  }, [])

  // A reply half written beside the text waits there while a narrower screen hides it.
  const [railed, setRailed] = useState(railMode)
  const waiting = railed && !railMode && !comments?.panelOpen
  if (railed !== (railMode || waiting)) setRailed(!railed)

  const draftCard =
    comments && draft ? (
      <div className="grid gap-2">
        <div className="flex items-center gap-2 text-sm font-semibold">
          <Avatar name={comments.me.name} userId={comments.me.id} size="md" decorative />
          {comments.me.name}
        </div>
        <Composer
          autoFocus
          label={t('new.label')}
          placeholder={t('new.placeholder')}
          submitLabel={t('new.send')}
          onSubmit={comments.submitDraft}
          onCancel={comments.cancelDraft}
        />
      </div>
    ) : null
  const { kept, place } = useKept(draftCard, draft !== null)
  if (!comments) return null

  const active = draft ? DRAFT : comments.activeId
  const items = [
    ...threads.map((thread) => ({ id: thread.id, top: tops.get(thread.id) })),
    ...(draft ? [{ id: DRAFT, top: tops.get(DRAFT) }] : []),
  ].flatMap((item) =>
    item.top === undefined
      ? []
      : [{ id: item.id, top: item.top, height: heights.get(item.id) ?? 96 }],
  )
  const placed = stackCards(items, active, GAP)

  return (
    <div
      ref={railRef}
      role={railMode ? 'region' : undefined}
      aria-label={railMode ? t('rail.label') : undefined}
      // Only the cards take the pointer: the empty rail must not cover the edge of the text.
      className={cn(
        'pointer-events-none absolute',
        railMode ? 'inset-y-0 right-16 w-72' : 'inset-0',
      )}
    >
      {kept}
      {railMode || waiting
        ? threads.map((thread) => (
            <RailCard
              key={thread.id}
              id={thread.id}
              hidden={waiting}
              y={placed.get(thread.id)}
              active={comments.activeId === thread.id}
              onHeight={setHeight}
              onActivate={() => comments.activate(thread.id)}
              label={t('rail.thread', { name: thread.created_by?.name ?? t('body.formerMember') })}
            >
              <ThreadView thread={thread} variant="rail" active={comments.activeId === thread.id} />
            </RailCard>
          ))
        : null}
      {draft && railMode ? (
        <RailCard
          id={DRAFT}
          y={placed.get(DRAFT)}
          active
          onHeight={setHeight}
          label={t('new.label')}
        >
          <div ref={place} />
        </RailCard>
      ) : null}
      {draft && !railMode && floating ? (
        <div
          role="dialog"
          aria-label={t('new.label')}
          style={{ top: floating.top, left: floating.left, width: floating.width }}
          className="pointer-events-auto absolute z-20 rounded-lg border border-border-strong bg-raised p-3 shadow-pop motion-safe:animate-[comment-in_var(--duration-base)_var(--ease-out)]"
        >
          <div ref={place} />
        </div>
      ) : null}
    </div>
  )
}

function RailCard({
  id,
  y,
  active,
  hidden,
  onHeight,
  onActivate,
  label,
  children,
}: {
  id: string
  y: number | undefined
  active: boolean
  hidden?: boolean
  onHeight: (id: string, height: number) => void
  onActivate?: () => void
  label: string
  children: ReactNode
}) {
  const ref = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    const element = ref.current
    if (!element) return
    const measure = () => {
      if (element.offsetHeight) onHeight(id, element.offsetHeight)
    }
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    measure()
    return () => observer.disconnect()
  }, [id, onHeight])

  return (
    <section
      ref={ref}
      hidden={hidden}
      aria-label={label}
      data-thread-card={id}
      tabIndex={active ? -1 : 0}
      onClick={active ? undefined : onActivate}
      onKeyDown={(event) => {
        if (
          !active &&
          (event.key === 'Enter' || event.key === ' ') &&
          event.target === event.currentTarget
        ) {
          event.preventDefault()
          onActivate?.()
        }
      }}
      style={{
        transform: `translateY(${y ?? 0}px)`,
        opacity: y === undefined ? 0 : undefined,
      }}
      className={cn(
        'pointer-events-auto absolute inset-x-0 top-0 rounded-lg border p-3 text-left',
        'transition-[transform,box-shadow,border-color,background-color] duration-(--duration-base) ease-out',
        active
          ? 'z-10 -translate-x-1 border-border-strong bg-raised shadow-pop'
          : 'cursor-pointer border-border bg-surface hover:border-border-strong',
      )}
    >
      {children}
    </section>
  )
}
