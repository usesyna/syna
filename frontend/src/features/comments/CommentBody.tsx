import { FileText, Lock } from 'lucide-react'
import { Fragment } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { iconXs } from '@/components/ui/icon'
import { ItemIcon } from '@/features/memories/marks'
import { pagePaths } from '@/features/pages/paths'
import { InvitedMention } from '@/features/people/invited'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import type { CommentNode, CommentReferences } from './api'
import { referenceLabel } from './references'

const chip =
  'inline-flex max-w-full items-baseline gap-1 rounded-xs px-1 align-baseline font-medium [&>span]:truncate'

/** The text of a comment, with its links and references as the reader may see them. */
export function CommentBody({
  body,
  references,
  workspace,
  className,
}: {
  body: CommentNode[]
  references: CommentReferences
  workspace: Workspace
  className?: string
}) {
  const { t } = useTranslation('comments')
  const projects = useProjects(workspace.id).data
  const slugOf = (projectId: string | null | undefined) =>
    projects?.find((project) => project.id === projectId)?.slug

  const rendered = body.map((node, index): ReactNode => {
    if (node.type === 'hardBreak') return <br key={index} />
    if (node.type === 'text') {
      let content: ReactNode = node.text
      for (const mark of node.marks ?? []) {
        if (mark.type === 'bold') content = <strong className="font-semibold">{content}</strong>
        else if (mark.type === 'italic') content = <em>{content}</em>
        else if (mark.type === 'underline') content = <u>{content}</u>
        else if (mark.type === 'strike') content = <s>{content}</s>
        else if (mark.type === 'code')
          content = (
            <code className="rounded-xs bg-muted px-1 font-mono text-[0.9em]">{content}</code>
          )
        else if (mark.type === 'link')
          content = (
            <a
              href={mark.attrs.href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-secondary-text underline decoration-secondary-text/40 underline-offset-2 hover:decoration-secondary-text"
            >
              {content}
            </a>
          )
      }
      return <Fragment key={index}>{content}</Fragment>
    }
    if (node.type === 'userMention') {
      const user = references.users.find((item) => item.id === node.attrs.userId)
      if (user?.invited) {
        const email = user.invited === 'invited' ? null : user.name
        return (
          <InvitedMention
            key={index}
            person={{ id: user.id, state: user.invited, email, user_id: null }}
          />
        )
      }
      return (
        <span key={index} className="font-semibold text-secondary-text">
          @{referenceLabel(references, 'userMention', node.attrs.userId, t)}
        </span>
      )
    }
    if (node.type === 'pageMention') {
      const page = references.pages.find((item) => item.page_id === node.attrs.pageId)
      const label = referenceLabel(references, 'pageMention', node.attrs.pageId, t)
      const slug = page?.state === 'available' ? slugOf(page.project_id) : undefined
      if (!slug) {
        return (
          <span key={index} className={cn(chip, 'bg-muted text-fg-subtle')}>
            <Lock aria-hidden className={iconXs} />
            <span>{label}</span>
          </span>
        )
      }
      return (
        <Link
          key={index}
          to={pagePaths.page(workspace.slug, slug, node.attrs.pageId)}
          className={cn(chip, 'bg-subtle text-fg hover:bg-muted')}
        >
          {page?.icon ? (
            <span aria-hidden>{page.icon}</span>
          ) : (
            <FileText aria-hidden className={iconXs} />
          )}
          <span>{label}</span>
        </Link>
      )
    }
    const cited = references.items.find((item) => item.item_id === node.attrs.itemId)?.item
    const label = referenceLabel(references, 'memoryCitation', node.attrs.itemId, t)
    if (cited?.state !== 'available' || !cited.id) {
      return (
        <span key={index} className={cn(chip, 'bg-muted text-fg-subtle')}>
          <Lock aria-hidden className={iconXs} />
          <span>{label}</span>
        </span>
      )
    }
    return (
      <Link
        key={index}
        to={paths.memory(workspace.slug, cited.id)}
        className={cn(chip, 'bg-subtle text-fg hover:bg-muted')}
      >
        <ItemIcon item={cited} className={cn(iconXs, 'self-center')} />
        <span>{label}</span>
      </Link>
    )
  })

  return <div className={cn('break-words whitespace-pre-wrap', className)}>{rendered}</div>
}
