import { ArrowDownUp, Inbox, MessageSquare, X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { LoadError } from '@/components/LoadError'
import { Chip, Count } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { EmptyState } from '@/components/ui/EmptyState'
import { modKeyLabel } from '@/components/ui/Kbd'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import type { CommentThread } from './api'
import { useComments } from './CommentsContext'
import { Composer } from './Composer'
import { commentPaths } from './paths'
import { ThreadView } from './Thread'

type Sort = 'position' | 'recent'
type Status = 'open' | 'resolved'

/** Whether the person took part in a thread: opened it, replied, or was mentioned. */
function involves(thread: CommentThread, userId: string): boolean {
  return (
    thread.created_by?.id === userId ||
    thread.comments.some(
      (comment) =>
        comment.author?.id === userId ||
        comment.body?.some((node) => node.type === 'userMention' && node.attrs.userId === userId),
    )
  )
}

/**
 * Every thread of the page: open and resolved, on the whole page or on a
 * passage, including those whose passage was deleted. A side sheet, or a
 * bottom sheet on a phone.
 */
export function CommentsPanel() {
  const { t } = useTranslation('comments')
  const comments = useComments()
  const phone = useMediaQuery(NARROW_SCREEN)
  if (!comments) return null
  return (
    // Not modal: the text stays usable beside it, and so do the toasts with their Undo.
    <DialogPrimitive.Root
      modal={false}
      open={comments.panelOpen}
      onOpenChange={comments.setPanelOpen}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Content
          aria-describedby={undefined}
          onInteractOutside={(event) => {
            const target = event.target as Element | null
            // An Undo in a toast, or a highlighted passage, keeps the panel open.
            if (target?.closest?.('[data-swipe-direction], [data-comment-thread]')) {
              event.preventDefault()
            }
          }}
          className={cn(
            'fixed z-40 flex flex-col bg-panel shadow-dialog outline-none',
            phone
              ? 'inset-x-0 bottom-0 max-h-[88dvh] rounded-t-lg border-t border-border motion-safe:animate-[sheet-up_var(--duration-base)_var(--ease-out)]'
              : 'inset-y-0 right-0 w-(--panel-width) max-w-full border-l border-border motion-safe:animate-[sheet-in_var(--duration-base)_var(--ease-out)]',
          )}
        >
          {phone ? (
            <span
              aria-hidden
              className="mx-auto mt-2 h-1 w-9 shrink-0 rounded-full bg-border-strong"
            />
          ) : null}
          <header className="flex h-(--topbar-height) shrink-0 items-center gap-2 border-b border-border pr-2 pl-4">
            <MessageSquare aria-hidden className="text-fg-subtle" />
            <DialogPrimitive.Title className="mr-auto font-display text-lg font-semibold tracking-heading">
              {t('panel.title')}
            </DialogPrimitive.Title>
            <DialogPrimitive.Close asChild>
              <IconButton label={t('panel.close')} icon={<X aria-hidden />} tooltip={false} />
            </DialogPrimitive.Close>
          </header>
          {comments.panelOpen ? <PanelBody /> : null}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

function PanelBody() {
  const { t } = useTranslation('comments')
  const comments = useComments()!
  const active = comments.activeId
  const activeThread = comments.threads.find((thread) => thread.id === active)
  const [status, setStatus] = useState<Status>(activeThread?.status ?? 'open')
  const [mine, setMine] = useState(false)
  const [sort, setSort] = useState<Sort>('position')

  // The thread asked for is in view.
  useEffect(() => {
    if (!active) return
    const frame = requestAnimationFrame(() =>
      document
        .querySelector(`[data-panel-thread="${active}"]`)
        ?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }),
    )
    return () => cancelAnimationFrame(frame)
  }, [active])

  const counts = {
    open: comments.threads.filter((thread) => thread.status === 'open').length,
    resolved: comments.threads.filter((thread) => thread.status === 'resolved').length,
  }
  const position = (thread: CommentThread) => comments.order.get(thread.id) ?? Infinity
  const listed = comments.threads
    .filter((thread) => thread.status === status)
    .filter((thread) => !mine || involves(thread, comments.me.id))
    .sort((a, b) =>
      sort === 'recent' || (!a.anchored && !b.anchored)
        ? Date.parse(b.last_activity_at) - Date.parse(a.last_activity_at)
        : position(a) - position(b) || Date.parse(a.created_at) - Date.parse(b.created_at),
    )
  const onPage = listed.filter((thread) => !thread.anchored)
  const inText = listed.filter((thread) => thread.anchored)

  return (
    <>
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-4 py-2.5">
        <SegmentedControl<Status>
          label={t('panel.status')}
          value={status}
          onValueChange={setStatus}
          options={[
            {
              value: 'open',
              label: (
                <>
                  {t('panel.open')}
                  <Count value={counts.open} className="bg-transparent px-0" />
                </>
              ),
            },
            {
              value: 'resolved',
              label: (
                <>
                  {t('panel.resolved')}
                  <Count value={counts.resolved} className="bg-transparent px-0" />
                </>
              ),
            },
          ]}
        />
        <Chip pressed={mine} onClick={() => setMine(!mine)}>
          {t('panel.mine')}
        </Chip>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton
              className="ml-auto"
              label={t('panel.sortLabel', {
                sort: sort === 'recent' ? t('panel.sortRecent') : t('panel.sortPosition'),
              })}
              icon={<ArrowDownUp aria-hidden />}
            />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuRadioGroup value={sort} onValueChange={(value) => setSort(value as Sort)}>
              <DropdownMenuRadioItem value="position">
                {t('panel.sortPosition')}
              </DropdownMenuRadioItem>
              <DropdownMenuRadioItem value="recent">{t('panel.sortRecent')}</DropdownMenuRadioItem>
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        {status === 'open' ? (
          <div className="border-b border-border px-4 py-3">
            <Composer
              compact
              label={t('page.label')}
              placeholder={t('page.placeholder')}
              submitLabel={t('new.send')}
              onSubmit={comments.createPageThread}
            />
          </div>
        ) : null}

        {comments.loading ? (
          <div aria-busy className="grid gap-5 px-4 py-4">
            <span className="sr-only">{t('panel.loading')}</span>
            {[0, 1, 2].map((row) => (
              <div key={row} className="grid grid-cols-[1.5rem_1fr] gap-2">
                <Skeleton className="size-6 rounded-full" />
                <div className="grid gap-1.5">
                  <Skeleton className="w-1/3" />
                  <Skeleton className="w-full" />
                  <Skeleton className="w-2/3" />
                </div>
              </div>
            ))}
          </div>
        ) : comments.error ? (
          <LoadError error={comments.error} onRetry={comments.retry} className="m-4" />
        ) : listed.length === 0 ? (
          <EmptyState
            className="px-4 py-6"
            icon={status === 'open' ? MessageSquare : Inbox}
            title={
              mine
                ? t('panel.emptyMine')
                : status === 'open'
                  ? t('panel.emptyOpen')
                  : t('panel.emptyResolved')
            }
            description={
              status === 'open'
                ? comments.canAnchor
                  ? t('panel.emptyOpenHint', { shortcut: `${modKeyLabel()}⇧M` })
                  : t('panel.emptyOpenHintReader')
                : t('panel.emptyResolvedHint')
            }
          />
        ) : (
          <>
            <ThreadGroup title={t('panel.onPage')} threads={onPage} />
            <ThreadGroup title={t('panel.inText')} threads={inText} />
          </>
        )}
      </div>

      <footer className="shrink-0 border-t border-border px-4 py-2.5 text-sm">
        <Link
          to={commentPaths.mine(comments.workspace.slug)}
          onClick={() => comments.setPanelOpen(false)}
          className="font-medium text-secondary-text hover:underline"
        >
          {t('panel.allMine')}
        </Link>
      </footer>
    </>
  )
}

function ThreadGroup({ title, threads }: { title: string; threads: CommentThread[] }) {
  const comments = useComments()!
  if (threads.length === 0) return null
  return (
    <section className="px-2 pt-3 pb-1">
      <h3 className="px-2 pb-1.5 text-xs font-semibold text-fg-subtle">{title}</h3>
      <ul className="grid gap-1">
        {threads.map((thread) => {
          const active = comments.activeId === thread.id
          return (
            <li
              key={thread.id}
              data-panel-thread={thread.id}
              onFocusCapture={() => {
                if (!active) comments.activate(thread.id)
              }}
              className={cn(
                'rounded-md border px-2.5 py-3 transition-colors duration-(--duration-fast) ease-out',
                active ? 'border-border-strong bg-surface shadow-control' : 'border-transparent',
              )}
            >
              <ThreadView thread={thread} variant="panel" active={active} />
            </li>
          )
        })}
      </ul>
    </section>
  )
}
