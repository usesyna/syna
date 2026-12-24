import { ExternalLink, FileText, Lightbulb, Lock, Paperclip } from 'lucide-react'
import { Fragment, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import { iconSm, iconXs } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { calloutLook } from '@/features/pages/calloutLook'
import type { Schemas } from '@/api/client'
import { DateChip } from '@/features/pages/editor/DateMention'
import { Formula } from '@/features/pages/editor/MathBlock'
import { Outline } from '@/features/pages/editor/OutlineBlocks'
import { BookmarkCard, EmbedFrame } from '@/features/pages/editor/WebBlocks'
import { PublicChartBlock } from './PublicChartBlock'

/** A node of the ProseMirror JSON of a page, as the public reader receives it. */
export interface DocNode {
  type: string
  attrs?: Record<string, unknown>
  content?: DocNode[]
  text?: string
  marks?: { type: string; attrs?: Record<string, unknown> }[]
}

interface RenderContext {
  /** The headings of the page, by their place among those with a text. */
  headings: { id: string; text: string; level: number }[]
  /** The address of a page of the link, or null when it is not part of it. */
  pageHref: (pageId: string) => string | null
  pageTitle: (pageId: string) => string | null
  /** The sub-pages of this page that the link serves, for the block that lists them. */
  subpages: string[]
  embed?: (pageId: string, viewId: string, height?: number) => ReactNode
}

const LIST_TYPES = new Set(['bulletListItem', 'numberedListItem', 'checkListItem'])

// The text colours and highlights of the editor, in the tokens of the theme.
const TEXT_COLORS: Record<string, string> = {
  gray: 'text-fg-muted',
  brown: 'text-identity-3',
  red: 'text-danger-text',
  orange: 'text-accent-text',
  yellow: 'text-warning-text',
  green: 'text-success-text',
  blue: 'text-info-text',
  purple: 'text-identity-4',
  pink: 'text-identity-2',
}
const BACKGROUNDS: Record<string, string> = {
  gray: 'bg-muted',
  brown: 'bg-warning-soft',
  red: 'bg-danger-soft',
  orange: 'bg-accent-soft',
  yellow: 'bg-warning-soft',
  green: 'bg-success-soft',
  blue: 'bg-info-soft',
  purple: 'bg-info-soft',
  pink: 'bg-accent-soft',
}

function str(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function alignment(attrs: DocNode['attrs']): CSSProperties | undefined {
  const value = str(attrs?.textAlignment)
  return value && value !== 'left' ? { textAlign: value as CSSProperties['textAlign'] } : undefined
}

function blockColors(attrs: DocNode['attrs']): string | undefined {
  return cn(TEXT_COLORS[str(attrs?.textColor)], BACKGROUNDS[str(attrs?.backgroundColor)])
}

/** The page, read-only, laid out like the editor shows it, without loading the editor. */
export function PublicDocument({
  doc,
  pageHref,
  pageTitle,
  subpages = [],
  embed,
}: { doc: DocNode | null } & Omit<RenderContext, 'subpages' | 'headings'> &
  Partial<Pick<RenderContext, 'subpages'>>) {
  const group = doc?.content?.find((node) => node.type === 'blockGroup')
  if (!group) return null
  return (
    <div className="syna-public-doc">
      {renderGroup(group, {
        pageHref,
        pageTitle,
        subpages,
        embed,
        headings: headingsIn(group).map((heading, index) => ({ ...heading, id: String(index) })),
      })}
    </div>
  )
}

/** The text of a block, without what is not text. */
function words(node: DocNode): string {
  return (node.text ?? '') + (node.content ?? []).map(words).join('')
}

function headingsIn(node: DocNode): { text: string; level: number }[] {
  if (node.type === 'heading') {
    const text = words(node).trim()
    return text ? [{ text, level: Number(node.attrs?.level) || 1 }] : []
  }
  return (node.content ?? []).flatMap(headingsIn)
}

/** Whether the page lists its sub-pages in its body: the list under it is then not repeated. */
export function listsSubpages(doc: DocNode | null | undefined): boolean {
  if (!doc) return false
  return doc.type === 'childPages' || (doc.content ?? []).some(listsSubpages)
}

export function publicPageIsWide(fullWidth?: boolean | null): boolean {
  return fullWidth ?? true
}

/** The share of the row a column takes, as the editor writes it; 1 when it is not a usable number. */
export function columnWidth(column: DocNode): number {
  const width = Number(column.attrs?.width)
  return Number.isFinite(width) && width > 0 ? width : 1
}

function Columns({ node, context }: { node: DocNode; context: RenderContext }) {
  const columns = (node.content ?? []).filter((child) => child.type === 'column')
  // What is left when the others held only what a public page leaves out: the full width.
  if (columns.length === 1) return <>{renderGroup(columns[0]!, context)}</>
  return (
    <div className="columns">
      {columns.map((column, index) => (
        <div
          key={index}
          className="column"
          style={{ '--column-width': columnWidth(column) } as CSSProperties}
        >
          {renderGroup(column, context)}
        </div>
      ))}
    </div>
  )
}

function renderGroup(group: DocNode, context: RenderContext): ReactNode {
  const containers = group.content ?? []
  const out: ReactNode[] = []
  let index = 0
  while (index < containers.length) {
    if (containers[index]?.type === 'columnList') {
      out.push(<Columns key={index} node={containers[index]!} context={context} />)
      index += 1
      continue
    }
    const type = containers[index]?.content?.[0]?.type ?? ''
    if (LIST_TYPES.has(type)) {
      const run: DocNode[] = []
      while (index < containers.length && containers[index]?.content?.[0]?.type === type) {
        run.push(containers[index]!)
        index += 1
      }
      const items = run.map((container, position) => (
        <ListItem key={position} container={container} context={context} />
      ))
      if (type === 'numberedListItem') {
        const start = Number(run[0]?.content?.[0]?.attrs?.start) || undefined
        out.push(
          <ol key={`list-${index}`} start={start}>
            {items}
          </ol>,
        )
      } else {
        out.push(
          <ul
            key={`list-${index}`}
            className={type === 'checkListItem' ? 'is-checklist' : undefined}
          >
            {items}
          </ul>,
        )
      }
      continue
    }
    out.push(<Block key={index} container={containers[index]!} context={context} />)
    index += 1
  }
  return out
}

function children(container: DocNode, context: RenderContext): ReactNode {
  const nested = container.content?.find((node) => node.type === 'blockGroup')
  return nested ? <div className="nested">{renderGroup(nested, context)}</div> : null
}

/** Tabs for a reader: every one stays in the page, for search engines and print. */
function PublicTabs({ container, context }: { container: DocNode; context: RenderContext }) {
  const { t } = useTranslation('pages')
  const [chosen, setChosen] = useState(0)
  const group = container.content?.find((node) => node.type === 'blockGroup')
  const tabs = (group?.content ?? []).filter((child) => child.content?.[0]?.type === 'tab')
  return (
    <div className="tabs">
      <div
        role="tablist"
        className="flex gap-1 overflow-x-auto border-b border-border print:hidden"
      >
        {tabs.map((tab, index) => (
          <button
            key={index}
            type="button"
            role="tab"
            aria-selected={index === chosen}
            onClick={() => setChosen(index)}
            className={cn(
              '-mb-px max-w-60 shrink-0 cursor-pointer truncate border-b-2 px-2 py-1.5 text-sm font-medium',
              index === chosen
                ? 'border-secondary text-fg'
                : 'border-transparent text-fg-muted hover:text-fg',
            )}
          >
            {str(tab.content?.[0]?.attrs?.title) || t('tabs.untitled')}
          </button>
        ))}
      </div>
      {tabs.map((tab, index) => {
        const inside = tab.content?.find((node) => node.type === 'blockGroup')
        return (
          <div
            key={index}
            role="tabpanel"
            data-tab-panel={index}
            className={cn(index !== chosen && 'hidden print:block')}
          >
            {inside ? renderGroup(inside, context) : null}
          </div>
        )
      })}
    </div>
  )
}

function ListItem({ container, context }: { container: DocNode; context: RenderContext }) {
  const { t } = useTranslation('sharing')
  const block = container.content?.[0]
  if (!block) return null
  if (block.type === 'checkListItem') {
    const checked = block.attrs?.checked === true || block.attrs?.checked === 'true'
    return (
      <li className={cn('check', checked && 'is-checked')}>
        <span
          role="img"
          aria-label={checked ? t('public.checked') : t('public.unchecked')}
          className="box"
        />
        <span style={alignment(block.attrs)}>{inline(block.content, context)}</span>
        {children(container, context)}
      </li>
    )
  }
  return (
    <li>
      <span style={alignment(block.attrs)} className={blockColors(block.attrs)}>
        {inline(block.content, context)}
      </span>
      {children(container, context)}
    </li>
  )
}

function Block({ container, context }: { container: DocNode; context: RenderContext }) {
  const { t } = useTranslation('sharing')
  const block = container.content?.[0]
  if (!block) return null
  const attrs = block.attrs
  const style = alignment(attrs)
  const colors = blockColors(attrs)
  let element: ReactNode
  switch (block.type) {
    case 'heading': {
      const level = Math.min(Math.max(Number(attrs?.level) || 1, 1), 5)
      const Tag = `h${level + 1}` as 'h2'
      element = (
        <Tag style={style} className={colors} data-heading={words(block) ? '' : undefined}>
          {inline(block.content, context)}
        </Tag>
      )
      if (attrs?.isToggleable) {
        element = (
          <details>
            <summary>{element}</summary>
            {children(container, context)}
          </details>
        )
        return element
      }
      break
    }
    case 'quote':
      element = (
        <blockquote style={style} className={colors}>
          {inline(block.content, context)}
        </blockquote>
      )
      break
    case 'codeBlock':
      element = (
        <pre data-language={str(attrs?.language) || undefined}>
          <code>{(block.content ?? []).map((node) => node.text ?? '').join('')}</code>
        </pre>
      )
      break
    case 'divider':
      element = <hr />
      break
    case 'toggleListItem':
      return (
        <details className="toggle">
          <summary className={colors}>{inline(block.content, context)}</summary>
          {children(container, context)}
        </details>
      )
    case 'table':
      element = <Table node={block} context={context} />
      break
    case 'image':
    case 'video':
    case 'audio':
    case 'file': {
      const url = str(attrs?.url)
      const caption = str(attrs?.caption)
      const width = Number(attrs?.previewWidth) || undefined
      if (!url) {
        // A file the link does not serve: the same room, and nothing about what it was.
        element = (
          <div
            aria-hidden
            className={cn('media-placeholder', block.type !== 'image' && 'is-file')}
            style={width && block.type === 'image' ? { width, maxWidth: '100%' } : undefined}
          />
        )
        break
      }
      if (block.type === 'image') {
        element = (
          <figure style={style}>
            <img
              src={url}
              alt={caption || str(attrs?.name)}
              loading="lazy"
              decoding="async"
              style={width ? { width, maxWidth: '100%' } : undefined}
            />
            {caption ? <figcaption>{caption}</figcaption> : null}
          </figure>
        )
      } else if (block.type === 'video') {
        element = <video src={url} controls preload="metadata" className="media" />
      } else if (block.type === 'audio') {
        element = <audio src={url} controls preload="metadata" />
      } else {
        element = (
          <p>
            <a href={url} target="_blank" rel="noopener noreferrer nofollow" className="file">
              <Paperclip aria-hidden className={iconSm} />
              {str(attrs?.name) || caption || t('public.file')}
            </a>
          </p>
        )
      }
      break
    }
    case 'siteEmbed':
      element = context.embed?.(
        str(attrs?.pageId),
        str(attrs?.viewId),
        typeof attrs?.height === 'number' ? attrs.height : undefined,
      ) ?? <Placeholder icon={<Lock aria-hidden />}>{t('public.privatePage')}</Placeholder>
      break
    case 'publicDatabaseChart':
      element = attrs?.chart ? (
        <PublicChartBlock
          data={attrs as unknown as Schemas['PublicChart']}
          pageHref={context.pageHref}
          pageTitle={context.pageTitle}
        />
      ) : null
      break
    case 'childPages': {
      // Only the sub-pages the link serves; with none, nothing at all.
      if (context.subpages.length === 0) return null
      element = (
        <nav aria-label={t('public.subpages')}>
          <ul className="grid gap-px">
            {context.subpages.map((id) => (
              <li key={id}>
                <Link
                  to={context.pageHref(id) ?? '#'}
                  className="-mx-2 flex min-h-8 items-center gap-2 rounded-sm px-2 py-1 font-medium text-fg no-underline hover:bg-subtle"
                >
                  <FileText aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
                  <span className="min-w-0 truncate">{context.pageTitle(id) || t('untitled')}</span>
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      )
      break
    }
    case 'tabs':
      return <PublicTabs container={container} context={context} />
    case 'button':
      element = str(attrs?.url) ? (
        <p>
          <Button asChild variant="secondary" size="sm" className="syna-card">
            <a href={str(attrs?.url)} target="_blank" rel="noopener noreferrer nofollow">
              {str(attrs?.label) || str(attrs?.url)}
              <ExternalLink aria-hidden className="size-3.5" />
            </a>
          </Button>
        </p>
      ) : null
      break
    case 'tableOfContents':
      element = (
        <Outline
          headings={context.headings}
          onChoose={(id) =>
            document
              .querySelectorAll('.syna-public-doc :is(h2, h3, h4, h5, h6)[data-heading]')
              [Number(id)]?.scrollIntoView({ behavior: 'smooth', block: 'start' })
          }
        />
      )
      break
    case 'math':
      element = <Formula expression={str(attrs?.expression)} />
      break
    case 'embed':
      element = str(attrs?.url) ? (
        <EmbedFrame url={str(attrs?.url)} height={Number(attrs?.height) || 400} />
      ) : null
      break
    case 'bookmark':
      element = (
        <BookmarkCard
          url={str(attrs?.url)}
          title={str(attrs?.title)}
          description={str(attrs?.description)}
          site={str(attrs?.site)}
          image={str(attrs?.image)}
        />
      )
      break
    case 'callout': {
      const look = calloutLook(attrs ?? {})
      element = (
        <aside className="callout" style={look.box}>
          <look.Icon aria-hidden style={look.accent} />
          <p>{inline(block.content, context)}</p>
        </aside>
      )
      break
    }
    default:
      element = (
        <p style={style} className={colors}>
          {inline(block.content, context)}
        </p>
      )
  }
  return (
    <>
      {element}
      {children(container, context)}
    </>
  )
}

function Table({ node, context }: { node: DocNode; context: RenderContext }) {
  const rows =
    node.content?.find((child) => child.type === 'tableContent')?.content ?? node.content ?? []
  return (
    <div className="table">
      <table>
        <tbody>
          {rows
            .filter((row) => row.type === 'tableRow')
            .map((row, rowIndex) => (
              <tr key={rowIndex}>
                {(row.content ?? []).map((cell, cellIndex) => {
                  const Cell = cell.type === 'tableHeader' ? 'th' : 'td'
                  return (
                    <Cell
                      key={cellIndex}
                      colSpan={Number(cell.attrs?.colspan) || undefined}
                      rowSpan={Number(cell.attrs?.rowspan) || undefined}
                    >
                      {(cell.content ?? []).map((paragraph, index) => (
                        <Fragment key={index}>
                          {index > 0 ? <br /> : null}
                          {inline(paragraph.content, context)}
                        </Fragment>
                      ))}
                    </Cell>
                  )
                })}
              </tr>
            ))}
        </tbody>
      </table>
    </div>
  )
}

function inline(nodes: DocNode[] | undefined, context: RenderContext): ReactNode {
  return (nodes ?? []).map((node, index) => <Inline key={index} node={node} context={context} />)
}

function Inline({ node, context }: { node: DocNode; context: RenderContext }) {
  const { t } = useTranslation('sharing')
  switch (node.type) {
    case 'text': {
      let content: ReactNode = node.text ?? ''
      for (const mark of node.marks ?? []) {
        const value = str(mark.attrs?.stringValue)
        if (mark.type === 'bold') content = <strong>{content}</strong>
        else if (mark.type === 'italic') content = <em>{content}</em>
        else if (mark.type === 'underline') content = <u>{content}</u>
        else if (mark.type === 'strike') content = <s>{content}</s>
        else if (mark.type === 'code') content = <code>{content}</code>
        else if (mark.type === 'textColor' && TEXT_COLORS[value])
          content = <span className={TEXT_COLORS[value]}>{content}</span>
        else if (mark.type === 'backgroundColor' && BACKGROUNDS[value])
          content = <mark className={cn(BACKGROUNDS[value], 'text-inherit')}>{content}</mark>
        else if (mark.type === 'link') {
          const href = str(mark.attrs?.href)
          if (/^(https?:|mailto:)/i.test(href)) {
            content = (
              <a href={href} target="_blank" rel="noopener noreferrer nofollow">
                {content}
              </a>
            )
          }
        }
      }
      return <>{content}</>
    }
    case 'siteFileLink': {
      const href = str(node.attrs?.href)
      return href.startsWith('/api/v1/public/sites/') ? (
        <a href={href}>{node.text || t('public.file')}</a>
      ) : null
    }
    case 'link': {
      // BlockNote's own link node, should a snapshot carry one.
      const href = str(node.attrs?.href)
      const text = inline(node.content, context)
      return /^(https?:|mailto:)/i.test(href) ? (
        <a href={href} target="_blank" rel="noopener noreferrer nofollow">
          {text}
        </a>
      ) : (
        <>{text}</>
      )
    }
    case 'hardBreak':
      return <br />
    case 'dateMention':
      return <DateChip date={str(node.attrs?.date)} />
    case 'pageMention': {
      const id = str(node.attrs?.pageId)
      const href = context.pageHref(id)
      const title = context.pageTitle(id) || t('untitled')
      if (!href)
        return <Placeholder icon={<Lock aria-hidden />}>{t('public.privatePage')}</Placeholder>
      return (
        <Link to={href} className="mention">
          <FileText aria-hidden className={iconXs} />
          <span>{title}</span>
        </Link>
      )
    }
    case 'mentionPlaceholder':
      return <Placeholder icon={<Lock aria-hidden />}>{t('public.privatePage')}</Placeholder>
    case 'citationPlaceholder':
      return <Placeholder icon={<Lightbulb aria-hidden />}>{t('public.source')}</Placeholder>
    case 'personPlaceholder':
      return <Placeholder>{t('public.someone')}</Placeholder>
    default:
      return node.content ? <>{inline(node.content, context)}</> : null
  }
}

function Placeholder({ icon, children }: { icon?: ReactNode; children: ReactNode }) {
  return (
    <span className="placeholder">
      {icon}
      {children}
    </span>
  )
}
