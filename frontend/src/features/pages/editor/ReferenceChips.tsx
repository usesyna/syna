import { createReactInlineContentSpec } from '@blocknote/react'
import {
  ArrowRight,
  ArrowUpRight,
  FileText,
  Lightbulb,
  Presentation,
  TriangleAlert,
} from 'lucide-react'
import { HoverCard } from 'radix-ui'
import { useEffect } from 'react'
import type { MouseEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { useMembers } from '@/features/people/api'
import { useProjects } from '@/api/hooks'
import {
  CITE_LINK_GAP,
  CitationChip,
  CitationUnavailable,
  DotSeparator,
} from '@/components/ui/Citation'
import { iconSm, iconXs } from '@/components/ui/icon'
import { itemIcon, itemLabel, plainText, sourceInfo } from '@/features/memories/describe'
import {
  ItemIcon,
  ItemLevel,
  TrustMark,
  useSourceName,
  useTypeName,
} from '@/features/memories/marks'
import { mirrorPath } from '@/lib/mirrors'
import { paths } from '@/lib/paths'
import { cn } from '@/lib/cn'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { pagePaths } from '../paths'
import { useReferences } from './references'
import type { PageCitation } from './references'

// Long titles stop before they take over the line.
const chipText = 'max-w-[min(24rem,calc(100%-1ch))] [&>span]:min-w-0 [&>span]:truncate'

/** Opens the target in the app; with ⌘ or Ctrl held, in a new tab. Text editing keeps the click. */
function useOpen(href: string | null) {
  const navigate = useNavigate()
  return (event: MouseEvent) => {
    event.preventDefault()
    if (!href) return
    if (event.metaKey || event.ctrlKey) window.open(href, '_blank', 'noopener')
    else void navigate(href)
  }
}

/** Waiting for the server to resolve a reference just written: the title if this person picked it. */
function PendingChip({ id, title, href }: { id: string; title?: string; href: string }) {
  const { t } = useTranslation('pages')
  const references = useReferences()
  const open = useOpen(href)
  useEffect(() => references?.expect(id), [references, id])
  return (
    <CitationChip
      // Only who picked the target knows its title, and may open it.
      href={title ? href : undefined}
      onClick={title ? open : undefined}
      source="generic"
      citeKey={title ?? t('references.loading')}
      aria-busy
      className={cn(chipText, !title && 'text-fg-subtle motion-safe:animate-pulse')}
    />
  )
}

export function MemoryCitationView({ itemId }: { itemId: string }) {
  const references = useReferences()
  const citation = references?.data?.citations.find((entry) => entry.item_id === itemId)
  if (!references) return <CitationUnavailable />
  if (!citation) {
    return (
      <PendingChip
        id={itemId}
        title={references.known(itemId)?.title}
        href={paths.memory(references.workspace.slug, itemId)}
      />
    )
  }
  if (citation.item.state === 'restricted') return <CitationUnavailable />
  if (citation.item.state === 'removed') return <CitationUnavailable removed />
  return <AvailableCitation citation={citation} />
}

function AvailableCitation({ citation }: { citation: PageCitation }) {
  const { t } = useTranslation('pages')
  const references = useReferences()!
  const { item } = citation
  const href =
    mirrorPath(references.workspace.slug, '-', citation) ??
    paths.memory(references.workspace.slug, citation.item_id)
  const open = useOpen(href)
  const total = references.data?.page_readers
  const fewer =
    references.canEdit &&
    citation.readers !== null &&
    total !== null &&
    total !== undefined &&
    citation.readers < total
  const hint = fewer
    ? t('references.fewerReaders', { count: citation.readers!, readers: citation.readers, total })
    : undefined

  return (
    <HoverCard.Root openDelay={250} closeDelay={150}>
      <HoverCard.Trigger asChild>
        <CitationChip
          href={href}
          onClick={open}
          source={sourceInfo(item.source_type ?? '').hue}
          icon={item.kind === 'fact' ? Lightbulb : itemIcon(item)}
          citeKey={itemLabel(item) || t('untitled')}
          linkLength={CITE_LINK_GAP}
          aria-description={hint}
          className={cn(chipText, fewer && 'border-warning hover:border-warning')}
        />
      </HoverCard.Trigger>
      <HoverCard.Portal>
        <HoverCard.Content
          side="bottom"
          align="start"
          alignOffset={-14}
          sideOffset={CITE_LINK_GAP}
          collisionPadding={8}
          className="z-50"
        >
          <ReferencePreview citation={citation} href={href} hint={hint} />
        </HoverCard.Content>
      </HoverCard.Portal>
    </HoverCard.Root>
  )
}

/** Enough to trust a citation without leaving the page: what it is, where it lives, how far it goes. */
function ReferencePreview({
  citation,
  href,
  hint,
}: {
  citation: PageCitation
  href: string
  hint?: string
}) {
  const { t } = useTranslation('pages')
  const { t: tCommon } = useTranslation()
  const references = useReferences()!
  const typeName = useTypeName()
  const sourceName = useSourceName()
  const project = useProjects(references.workspace.id).data?.find(
    (entry) => entry.id === citation.item.project_id,
  )
  const { item } = citation
  const excerpt = plainText(item.excerpt ?? '')
  const personal = references.workspace.kind === 'personal'
  return (
    <div
      role="group"
      aria-label={tCommon('citation.preview')}
      className="w-96 max-w-[calc(100vw-1rem)] rounded-md border border-border-strong bg-raised text-sm leading-normal text-fg shadow-pop"
    >
      <div className="px-3.5 pt-3 pb-3">
        <div className="flex items-center gap-1.5 text-xs text-fg-subtle">
          <ItemIcon item={item} className={cn(iconSm, 'shrink-0')} />
          <span className="truncate">{typeName(item)}</span>
          {project ? (
            <>
              <DotSeparator />
              <span className="truncate">{project.name}</span>
            </>
          ) : null}
        </div>
        <div className="mt-1.5 font-display text-lg leading-snug font-semibold tracking-heading">
          {itemLabel(item) || t('untitled')}
        </div>
        {excerpt && item.title ? (
          <p className="mt-1 line-clamp-3 text-fg-muted">{excerpt}</p>
        ) : null}
        {hint ? (
          <p className="mt-2 flex items-start gap-1.5 text-xs font-medium text-warning-text">
            <TriangleAlert aria-hidden className={cn(iconXs, 'mt-0.5 shrink-0')} />
            {hint}
          </p>
        ) : null}
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-border px-3.5 py-2 text-xs">
        {personal || item.level_rank === null || item.level_rank === undefined ? null : (
          <ItemLevel rank={item.level_rank} />
        )}
        <TrustMark item={item} />
        <span className="flex-1" />
        {item.url ? (
          <a
            href={item.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-0.5 font-semibold text-secondary-text hover:underline"
          >
            {tCommon('citation.openIn', { source: sourceName(item.source_type ?? '') })}
            <ArrowUpRight aria-hidden className={iconXs} />
          </a>
        ) : null}
        <Link
          to={href}
          className="inline-flex items-center gap-0.5 font-semibold text-secondary-text hover:underline"
        >
          {t('references.open')}
          <ArrowRight aria-hidden className={iconXs} />
        </Link>
      </div>
    </div>
  )
}

export function PageMentionView({ pageId }: { pageId: string }) {
  const { t } = useTranslation('pages')
  const references = useReferences()
  const mention = references?.data?.mentions.find((entry) => entry.page_id === pageId)
  const href = references ? pagePaths.page(references.workspace.slug, '-', pageId) : null
  const open = useOpen(href)
  if (!references) return <CitationUnavailable />
  if (!mention) {
    return <PendingChip id={pageId} title={references.known(pageId)?.title} href={href!} />
  }
  if (mention.state === 'restricted') return <CitationUnavailable />
  if (mention.state === 'removed') return <CitationUnavailable removed />
  const title = mention.title || t('untitled')
  return (
    <CitationChip
      href={href ?? undefined}
      onClick={open}
      source="generic"
      icon={FileText}
      glyph={
        mention.icon ? (
          <span aria-hidden className="text-[1.05em] leading-none">
            {mention.icon}
          </span>
        ) : undefined
      }
      citeKey={title}
      className={chipText}
    />
  )
}

export function WhiteboardMentionView({ whiteboardId }: { whiteboardId: string }) {
  const { t } = useTranslation('pages')
  const references = useReferences()
  const board = references?.data?.whiteboards.find((entry) => entry.whiteboard_id === whiteboardId)
  const href = references
    ? whiteboardPaths.board(references.workspace.slug, '-', whiteboardId)
    : null
  const open = useOpen(href)
  if (!references) return <CitationUnavailable />
  if (!board) {
    return (
      <PendingChip id={whiteboardId} title={references.known(whiteboardId)?.title} href={href!} />
    )
  }
  if (board.state === 'restricted') return <CitationUnavailable />
  if (board.state === 'removed') return <CitationUnavailable removed />
  return (
    <CitationChip
      href={href ?? undefined}
      onClick={open}
      source="generic"
      icon={Presentation}
      citeKey={board.title || t('untitled')}
      className={chipText}
    />
  )
}

// The chips are atoms inside the text: the editor keeps only the id.
function Atom({ children }: { children: ReactNode }) {
  return <span className="syna-reference">{children}</span>
}

export const memoryCitation = createReactInlineContentSpec(
  {
    type: 'memoryCitation',
    propSchema: { itemId: { default: '' } },
    content: 'none',
  },
  {
    render: ({ inlineContent }) => (
      <Atom>
        <MemoryCitationView itemId={inlineContent.props.itemId} />
      </Atom>
    ),
  },
)

export const pageMention = createReactInlineContentSpec(
  {
    type: 'pageMention',
    propSchema: { pageId: { default: '' } },
    content: 'none',
  },
  {
    render: ({ inlineContent }) => (
      <Atom>
        <PageMentionView pageId={inlineContent.props.pageId} />
      </Atom>
    ),
  },
)

export const whiteboardMention = createReactInlineContentSpec(
  {
    type: 'whiteboardMention',
    propSchema: { whiteboardId: { default: '' } },
    content: 'none',
  },
  {
    render: ({ inlineContent }) => (
      <Atom>
        <WhiteboardMentionView whiteboardId={inlineContent.props.whiteboardId} />
      </Atom>
    ),
  },
)

export const userMention = createReactInlineContentSpec(
  { type: 'userMention', propSchema: { userId: { default: '' } }, content: 'none' },
  {
    render: function PersonMention({ inlineContent }) {
      const workspace = useReferences()?.workspace
      const members = useMembers(workspace?.id ?? '', Boolean(workspace))
      const { t } = useTranslation('pages')
      const person = members.data?.find((member) => member.user_id === inlineContent.props.userId)
      return <span className="text-secondary-text">@{person?.name ?? t('references.person')}</span>
    },
  },
)
