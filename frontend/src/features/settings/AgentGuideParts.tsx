import { useQuery } from '@tanstack/react-query'
import { ChevronRight } from 'lucide-react'
import { Suspense } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { formatDateTime, formatNumber } from '@/lib/format'

export const GuideEditor = lazyWithRecovery(() => import('@/features/pages/editor/GuideEditor'))

type GuideText = Schemas['AgentGuideText']

const baseGuideKey = ['agent-guide', 'base'] as const

/** The base guide of Syna: the same on every server, sent to agents before any other. */
export function useBaseGuide() {
  return useQuery({
    queryKey: baseGuideKey,
    queryFn: (): Promise<GuideText> => unwrap(api.GET('/api/v1/instance/agent-guide/base')),
    staleTime: Infinity,
  })
}

/** Characters as the server counts them against the limit: code points. */
export function characters(text: string): number {
  return [...text].length
}

/** A part that opens and closes, with its summary always in view. */
function Disclosure({
  summary,
  aside,
  defaultOpen = false,
  children,
}: {
  summary: ReactNode
  aside?: ReactNode
  defaultOpen?: boolean
  children: ReactNode
}) {
  return (
    <details open={defaultOpen} className="group rounded-md border border-border bg-surface">
      <summary className="flex cursor-pointer list-none flex-wrap items-center gap-x-2 gap-y-1 px-4 py-3 text-sm [&::-webkit-details-marker]:hidden">
        <ChevronRight
          aria-hidden
          className={cn(iconSm, 'text-fg-subtle transition-transform group-open:rotate-90')}
        />
        <span className="font-semibold">{summary}</span>
        {aside && <span className="ms-auto flex items-center gap-2">{aside}</span>}
      </summary>
      <div className="border-t border-border px-4 py-3">{children}</div>
    </details>
  )
}

/** The base guide, read-only: what Syna itself tells every agent before the server's guide. */
export function BaseGuide() {
  const { t, i18n } = useTranslation('settings')
  const base = useBaseGuide()
  return (
    <Disclosure
      summary={t('agentGuide.base.title')}
      aside={
        <>
          <Badge>{t('agentGuide.base.readOnly')}</Badge>
          {base.data && (
            <span className="text-xs text-fg-muted tabular-nums">
              {t('agentGuide.characters', {
                count: base.data.length,
                formatted: formatNumber(base.data.length, i18n.language),
              })}
            </span>
          )}
        </>
      }
    >
      <p className="mb-3 max-w-(--measure) text-sm text-fg-muted">{t('agentGuide.base.help')}</p>
      {base.isPending ? (
        <ListLoading rows={3} />
      ) : base.isError ? (
        <LoadError error={base.error} onRetry={() => void base.refetch()} />
      ) : (
        // Written in English whatever the language of the interface.
        <div lang="en">
          <Suspense fallback={<ListLoading rows={3} />}>
            <GuideEditor content={base.data.content} editable={false} />
          </Suspense>
        </div>
      )}
    </Disclosure>
  )
}

/** One part of what an agent receives; `markdown` is null while it loads or when it failed. */
export interface PreviewPart {
  key: string
  label: string
  markdown: string | null
  /** Why it could not be read, with a way to try again. */
  error?: unknown
  onRetry?: () => void
  /** Why it is not shown, when trying again would not help. */
  note?: string
  /** The language of its text, when it is not the interface's. */
  lang?: string
}

/** What an agent receives, part after part, with the characters of each and of them all. */
export function AgentGuidePreview({ parts }: { parts: PreviewPart[] }) {
  const { t, i18n } = useTranslation('settings')
  const count = (value: number) =>
    t('agentGuide.characters', { count: value, formatted: formatNumber(value, i18n.language) })
  // A total only once every part is there: a part missing would make it look complete.
  const complete = parts.every((part) => part.markdown !== null)
  const blocked = parts.some((part) => part.markdown === null && part.note)
  const total = parts.reduce((sum, part) => sum + characters(part.markdown ?? ''), 0)
  return (
    <Disclosure
      summary={t('agentGuide.preview.title')}
      aside={
        <span className="text-xs text-fg-muted tabular-nums">
          {complete ? count(total) : blocked ? null : t('agentGuide.counting')}
        </span>
      }
    >
      <p className="mb-3 max-w-(--measure) text-sm text-fg-muted">{t('agentGuide.preview.help')}</p>
      <ol className="grid gap-4">
        {parts.map((part, index) => (
          <li key={part.key} className="grid gap-1.5">
            <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
              <span className="font-medium">
                <span className="me-1.5 text-fg-subtle tabular-nums">{index + 1}.</span>
                {part.label}
              </span>
              {part.markdown !== null && (
                <span className="text-xs text-fg-muted tabular-nums">
                  {count(characters(part.markdown))}
                </span>
              )}
            </div>
            {part.markdown === null ? (
              part.note ? (
                <p className="text-sm text-danger-text">{part.note}</p>
              ) : part.error ? (
                <LoadError error={part.error} onRetry={part.onRetry} />
              ) : (
                <ListLoading rows={1} />
              )
            ) : part.markdown ? (
              <pre
                lang={part.lang}
                className="max-h-64 overflow-auto rounded-sm bg-subtle px-3 py-2 font-mono text-xs leading-relaxed whitespace-pre-wrap text-fg-muted"
              >
                {part.markdown}
              </pre>
            ) : (
              <p className="text-sm text-fg-subtle">{t('agentGuide.preview.none')}</p>
            )}
          </li>
        ))}
      </ol>
    </Disclosure>
  )
}

const OUTLINE = ['places', 'naming', 'untouchable', 'people'] as const

/** The Markdown of the outline, in the language of the person writing the guide. */
export function useOutline(): string {
  const { t } = useTranslation('settings')
  return OUTLINE.map((section) => `### ${t(`agentGuide.outline.${section}.title`)}`).join('\n\n')
}

type Node = Record<string, unknown> & { content?: Node[] }

/** The outline's document with an empty paragraph under each heading, so that what is typed
 * below a heading is a paragraph and not part of the heading. */
export function withParagraphs(content: Node): Node {
  // Its id from the heading's: unique too, and made without a secure context.
  const below = (container: Node, index: number): Node[] =>
    container.type === 'blockContainer' && container.content?.[0]?.type === 'heading'
      ? [
          container,
          {
            type: 'blockContainer',
            attrs: {
              id: `${String((container.attrs as { id?: unknown } | undefined)?.id ?? index)}-text`,
            },
            content: [{ type: 'paragraph' }],
          },
        ]
      : [container]
  return {
    ...content,
    content: content.content?.map((group) =>
      group.type === 'blockGroup' ? { ...group, content: group.content?.flatMap(below) } : group,
    ),
  }
}

/** What a guide usually covers, and a way to start from it when the guide is empty. */
export function GuideOutline({
  defaultOpen,
  onUse,
  busy = false,
}: {
  defaultOpen: boolean
  /** Starts the guide from the outline; absent once the guide has text. */
  onUse?: () => void
  busy?: boolean
}) {
  const { t } = useTranslation('settings')
  return (
    <Disclosure defaultOpen={defaultOpen} summary={t('agentGuide.outline.title')}>
      <ul className="grid gap-2.5 text-sm sm:grid-cols-2">
        {OUTLINE.map((section) => (
          <li key={section}>
            <p className="font-medium">{t(`agentGuide.outline.${section}.title`)}</p>
            <p className="text-fg-muted">{t(`agentGuide.outline.${section}.hint`)}</p>
          </li>
        ))}
      </ul>
      {onUse && (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Button size="sm" loading={busy} onClick={onUse}>
            {t('agentGuide.outline.use')}
          </Button>
          <p className="text-xs text-fg-muted">{t('agentGuide.outline.useHelp')}</p>
        </div>
      )}
    </Disclosure>
  )
}

/** Whether the guide is saved, shown next to the button that saves it. */
export function GuideStatus({ state }: { state: 'saved' | 'unsaved' | 'saving' }) {
  const { t } = useTranslation('settings')
  return (
    <p
      className="me-1 inline-flex items-center gap-1.5 text-xs font-medium text-fg-muted"
      role="status"
    >
      <span
        aria-hidden
        className={cn(
          'size-1.5 rounded-full',
          state === 'unsaved' ? 'bg-warning' : state === 'saving' ? 'bg-fg-subtle' : 'bg-success',
        )}
      />
      {t(`agentGuide.state.${state}`)}
    </p>
  )
}

/** Who changed the guide last, and when. */
export function GuideEdited({
  editedAt,
  editedBy,
}: {
  editedAt: string | null | undefined
  editedBy: string | null | undefined
}) {
  const { t, i18n } = useTranslation('settings')
  if (!editedAt) return null
  const when = formatDateTime(editedAt, i18n.language)
  return (
    <p className="text-xs text-fg-muted">
      {editedBy
        ? t('agentGuide.editedBy', { name: editedBy, when })
        : t('agentGuide.edited', { when })}
    </p>
  )
}
