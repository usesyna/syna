import { EyeOff } from 'lucide-react'
import { memo } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import ReactMarkdown, { defaultUrlTransform } from 'react-markdown'
import type { Components } from 'react-markdown'
import { Link } from 'react-router'
import remarkGfm from 'remark-gfm'
import { MemoryCitationView, WhiteboardMentionView } from '@/features/pages/editor/ReferenceChips'
import { InvitedMention, useInvitedPerson } from '@/features/people/invited'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { Tooltip } from '@/components/ui/Tooltip'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { serverOrigin } from '@/lib/server'
import { useCustomEmoji, withCustomEmoji } from '../emoji/custom'
import { isEmojiOnly } from '../emoji/data'
import { useMentionGroups } from '../groups'
import { usePeopleDirectory } from '../people'
import { useChannelName } from '../names'
import { MessagePageMention } from '../references'
import { SourceMarker } from '../assistant/SourceMarker'

/*
 * The text of a message: Markdown, with references written `[[user:<id>]]`, `[[group:<id>]]`,
 * `[[channel:<id>]]`, `[[page:<id>]]`, `[[whiteboard:<id>]]`, `[[memory:<id>]]`, `[[everyone]]`,
 * `[[here]]` and `[[syna]]` (backend messaging/references.py). References become links with
 * a `syna:` address before the Markdown is read, and are drawn as chips.
 * Raw HTML is dropped and images are not loaded from the text.
 */

const REFERENCE =
  /\[\[(?:(user|group|channel|page|whiteboard|memory):([0-9a-fA-F-]{36})|(everyone|here|syna))\]\]/g

export function withReferenceLinks(body: string): string {
  return body.replace(REFERENCE, (_, kind: string | undefined, id: string, broadcast) =>
    kind ? `[${kind}](syna:${kind}/${id})` : `[${broadcast}](syna:${broadcast})`,
  )
}

const OWN_LINK = /^\/w\/[^/]+\/p\/[^/]+\/(pages|whiteboards)\/([0-9a-fA-F-]{36})\/?$/

/**
 * A link pasted as it is to a page or a whiteboard of this app: the server lists it among
 * the references of the message, and it is drawn as the same chip as `[[page:<id>]]`.
 */
export function ownLink(
  href: string | undefined,
): { kind: 'page' | 'whiteboard'; id: string } | null {
  if (!href) return null
  try {
    const url = new URL(href, serverOrigin)
    if (url.origin !== serverOrigin) return null
    const match = OWN_LINK.exec(url.pathname)
    if (!match) return null
    return { kind: match[1] === 'pages' ? 'page' : 'whiteboard', id: match[2]!.toLowerCase() }
  } catch {
    return null
  }
}

function urlTransform(url: string): string {
  return url.startsWith('syna:') ? url : defaultUrlTransform(url)
}

export function Mention({ children, mine = false }: { children: ReactNode; mine?: boolean }) {
  return (
    <span
      className={cn(
        'rounded-xs px-1 pt-px pb-0.5 font-medium whitespace-nowrap',
        mine ? 'bg-secondary text-on-secondary' : 'bg-secondary-soft text-secondary-text',
      )}
    >
      {children}
    </span>
  )
}

/** Who a mention names: a person or a bot of the workspace, or someone who has not joined yet. */
export function useMentioned(userId: string) {
  const people = usePeopleDirectory()
  const id = userId.toLowerCase()
  const known = people.loading || Boolean(people.name(id))
  const invited = useInvitedPerson(useCurrentWorkspace(), known ? undefined : id)
  const waiting = invited && invited.state !== 'joined' ? invited : undefined
  return { name: people.name(invited?.user_id ?? id), invited: waiting }
}

function UserMention({ userId, me }: { userId: string; me: string }) {
  const { t } = useTranslation('conversations')
  const { name, invited } = useMentioned(userId)
  if (invited) return <InvitedMention person={invited} className="whitespace-nowrap" />
  return <Mention mine={userId === me}>@{name ?? t('people.someone')}</Mention>
}

/** `@design`, with who is in it on hover. */
export function GroupMention({ groupId }: { groupId: string }) {
  const { t } = useTranslation('conversations')
  const people = usePeopleDirectory()
  const group = useMentionGroups().data?.find((item) => item.id === groupId.toLowerCase())
  const names = group?.member_ids.map((id) => people.name(id) ?? t('people.someone'))
  const chip = (
    <Mention mine={group?.member_ids.includes(people.me)}>
      @{group?.name ?? t('groups.gone')}
    </Mention>
  )
  return names?.length ? (
    <Tooltip content={names.join(', ')}>
      <span>{chip}</span>
    </Tooltip>
  ) : (
    chip
  )
}

function ChannelMention({ conversationId }: { conversationId: string }) {
  const { t } = useTranslation('conversations')
  const people = usePeopleDirectory()
  const name = useChannelName(conversationId)
  if (!name) return <Mention>#{t('references.privateChannel')}</Mention>
  return (
    <Link
      to={paths.conversation(people.workspaceSlug, conversationId)}
      className="rounded-xs bg-secondary-soft px-1 pt-px pb-0.5 font-medium whitespace-nowrap text-secondary-text hover:underline"
    >
      #{name}
    </Link>
  )
}

function makeComponents(me: string, emojiById: Map<string, { url: string }>): Components {
  return {
    a: ({ href, children }) => {
      if (href?.startsWith('syna:')) {
        const [kind, id] = href.slice(5).split('/')
        if (kind === 'user' && id) return <UserMention userId={id} me={me} />
        if (kind === 'group' && id) return <GroupMention groupId={id} />
        if (kind === 'channel' && id) return <ChannelMention conversationId={id} />
        if (kind === 'page' && id) return <MessagePageMention pageId={id.toLowerCase()} />
        if (kind === 'whiteboard' && id) return <WhiteboardMentionView whiteboardId={id} />
        if (kind === 'memory' && id) return <MemoryCitationView itemId={id} />
        if (kind === 'everyone' || kind === 'here') return <Mention>@{kind}</Mention>
        if (kind === 'syna') return <Mention>@Syna</Mention>
        // A numbered citation of an answer of Syna (assistant/replies.ts).
        if (kind === 'source' && id) return <SourceMarker itemId={id} number={children} />
        if (kind === 'emoji' && id) {
          const emoji = emojiById.get(id)
          return emoji ? (
            <img
              src={emoji.url}
              alt={String(children)}
              title={String(children)}
              className="inline-block size-[1.3em] object-contain align-[-0.3em]"
            />
          ) : (
            <>{children}</>
          )
        }
      }
      const own = typeof children === 'string' && children === href ? ownLink(href) : null
      if (own?.kind === 'page') return <MessagePageMention pageId={own.id} />
      if (own?.kind === 'whiteboard') return <WhiteboardMentionView whiteboardId={own.id} />
      return (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer nofollow"
          className="font-medium text-secondary-text underline decoration-secondary-text/40 underline-offset-2 hover:decoration-secondary-text"
        >
          {children}
        </a>
      )
    },
    img: ({ alt }) => <span>{alt}</span>,
  }
}

// Chat rhythm: tighter than a page, the same marks.
const prose = cn(
  'text-[0.9375rem] leading-[1.55] text-fg break-words [overflow-wrap:anywhere]',
  '[&>*:first-child]:mt-0 [&_p]:mt-1.5 [&_ul]:mt-1.5 [&_ol]:mt-1.5 [&_pre]:mt-1.5 [&_blockquote]:mt-1.5',
  '[&_ul]:list-disc [&_ol]:list-decimal [&_ul]:pl-5 [&_ol]:pl-5 [&_li]:mt-0.5 [&_li::marker]:text-fg-subtle',
  '[&_strong]:font-semibold [&_del]:text-fg-muted',
  '[&_code]:rounded-xs [&_code]:bg-muted [&_code]:px-1 [&_code]:py-px [&_code]:font-mono [&_code]:text-[0.88em]',
  '[&_pre]:overflow-x-auto [&_pre]:rounded-sm [&_pre]:border [&_pre]:border-border [&_pre]:bg-subtle [&_pre]:px-3 [&_pre]:py-2 [&_pre]:text-sm [&_pre_code]:bg-transparent [&_pre_code]:p-0',
  '[&_blockquote]:border-l-2 [&_blockquote]:border-border-strong [&_blockquote]:pl-3 [&_blockquote]:text-fg-muted',
  '[&_h1,&_h2,&_h3,&_h4]:mt-2 [&_h1,&_h2,&_h3,&_h4]:font-semibold [&_h1,&_h2,&_h3,&_h4]:text-md',
  '[&_table]:block [&_table]:overflow-x-auto [&_table]:text-sm [&_td]:border [&_td]:border-border [&_td]:px-2 [&_th]:border [&_th]:border-border [&_th]:px-2',
)

export const MessageBody = memo(function MessageBody({
  body,
  me,
  withheld = false,
  className,
}: {
  body: string
  me: string
  /** An answer built from something the person cannot read now: a quiet line, never an empty bubble. */
  withheld?: boolean
  className?: string
}) {
  const custom = useCustomEmoji()
  const { t } = useTranslation('conversations')
  if (withheld) {
    return (
      <p className={cn('flex items-start gap-1.5 text-sm text-fg-subtle', className)}>
        <EyeOff aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
        <span>{t('message.withheld')}</span>
      </p>
    )
  }
  return (
    <div
      className={cn(
        prose,
        className,
        isEmojiOnly(body, custom.byValue) && 'text-[2rem] leading-[1.3]',
      )}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        urlTransform={urlTransform}
        components={makeComponents(me, custom.byId)}
      >
        {withCustomEmoji(withReferenceLinks(body), custom.byValue)}
      </ReactMarkdown>
    </div>
  )
})
