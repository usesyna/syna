import { useQuery } from '@tanstack/react-query'
import { Lock, RotateCcw, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { useProjects } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { useReferences } from '@/features/pages/editor/references'
import { cn } from '@/lib/cn'

/** How far ahead of the viewport a block starts reading what it shows. */
const NEAR = '600px 0px'

/** Becomes true once the element comes near the viewport, and stays true. */
export function useNear<T extends HTMLElement>(): [(element: T | null) => void, boolean] {
  const [element, setElement] = useState<T | null>(null)
  // Without an observer (tests, old browsers) everything loads at once.
  const [near, setNear] = useState(() => typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    if (!element || near) return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setNear(true)
      },
      { rootMargin: NEAR },
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [element, near])
  return [setElement, near]
}

/** The page the block is in, as the editor around it knows it. */
export function useHost() {
  const references = useReferences()
  const projects = useProjects(references?.workspace.id)
  return {
    references,
    workspace: references?.workspace,
    /** Whether this person may change the page, and so the blocks in it. */
    canEditPage: references?.canEdit ?? false,
    projectSlug: (projectId: string | null | undefined) =>
      projects.data?.find((project) => project.id === projectId)?.slug,
  }
}

/** Missing and forbidden are the same answer: the block says nothing about the target. */
export function failureOf(error: unknown): 'hidden' | 'other' | null {
  if (!error) return null
  return isApiError(error, 404) || isApiError(error, 403) ? 'hidden' : 'other'
}

/** Reads the target of a block: no retries for an answer that will not change. */
export function useTarget<T>(key: readonly unknown[], read: () => Promise<T>, enabled = true) {
  return useQuery({
    queryKey: key,
    queryFn: read,
    enabled,
    retry: (count, error) => failureOf(error) === 'other' && count < 2,
    refetchInterval: 60_000,
    staleTime: 15_000,
  })
}

/** A quiet frame in the flow of the page, for the states that are not the target itself. */
export function EmbedNote({
  icon,
  title,
  body,
  action,
  height,
  className,
}: {
  icon: ReactNode
  title: string
  body?: string
  action?: ReactNode
  height?: number
  className?: string
}) {
  return (
    <div
      className={cn(
        'flex w-full items-center gap-3 rounded-lg border border-dashed border-border bg-subtle px-4 py-3',
        className,
      )}
      style={height ? { minHeight: height } : undefined}
    >
      <span className="grid size-8 shrink-0 place-items-center rounded-md bg-muted text-fg-subtle [&_svg]:size-4">
        {icon}
      </span>
      <span className="grid min-w-0 flex-1 gap-0.5">
        <span className="text-sm font-medium text-fg-muted">{title}</span>
        {body ? <span className="text-xs leading-snug text-fg-subtle">{body}</span> : null}
      </span>
      {action}
    </div>
  )
}

/** The target exists, but this reader may not open it: nothing about it is shown. */
export function Restricted({ className }: { className?: string }) {
  const { t } = useTranslation('embeds')
  return (
    <EmbedNote
      icon={<Lock aria-hidden />}
      title={t('restricted.title')}
      body={t('restricted.body')}
      className={className}
    />
  )
}

/** The target was moved to the trash, or deleted for good. */
export function Removed({
  title,
  onRestore,
  restoring,
  onRemoveBlock,
  className,
}: {
  title: string
  onRestore?: () => void
  restoring?: boolean
  onRemoveBlock?: () => void
  className?: string
}) {
  const { t } = useTranslation('embeds')
  return (
    <EmbedNote
      className={className}
      icon={<Trash2 aria-hidden />}
      title={title}
      body={onRestore ? t('removed.restoreHelp') : t('removed.body')}
      action={
        onRestore ? (
          <Button size="sm" onClick={onRestore} loading={restoring}>
            <RotateCcw aria-hidden className={iconSm} />
            {t('removed.restore')}
          </Button>
        ) : onRemoveBlock ? (
          <Button size="sm" variant="ghost" onClick={onRemoveBlock}>
            {t('removed.removeBlock')}
          </Button>
        ) : null
      }
    />
  )
}

export function LoadFailed({ onRetry }: { onRetry: () => void }) {
  const { t } = useTranslation('embeds')
  return (
    <p className="rounded-lg border border-border px-4 py-3 text-sm text-danger-text">
      {t('failed')}{' '}
      <button
        type="button"
        onClick={onRetry}
        className="cursor-pointer font-semibold underline-offset-2 hover:underline"
      >
        {t('retry')}
      </button>
    </p>
  )
}
