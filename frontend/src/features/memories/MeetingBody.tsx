import { Markdown } from './Markdown'
import { MeetingActions } from './MeetingActions'
import { aroundActionItems, useMeetingActions } from './actionItems'
import type { MemoryDetail } from './api'

/**
 * The text of a meeting. Its action items are proposals: where it lists them there is
 * the list that creates issues, and the rest of the text reads as it was written.
 */
export function MeetingBody({ item }: { item: MemoryDetail }) {
  const proposals = useMeetingActions(item.id, true).data
  if (!proposals?.items.length) {
    return item.body_format === 'markdown' ? (
      <Markdown>{item.body}</Markdown>
    ) : (
      <p className="text-md leading-relaxed whitespace-pre-wrap">{item.body}</p>
    )
  }
  const parts =
    item.body_format === 'markdown' ? aroundActionItems(item.body, proposals.items.length) : null
  const list = <MeetingActions itemId={item.id} levelRank={item.level_rank} proposals={proposals} />
  if (!parts) {
    return (
      <>
        {item.body_format === 'markdown' ? (
          <Markdown>{item.body}</Markdown>
        ) : (
          <p className="text-md leading-relaxed whitespace-pre-wrap">{item.body}</p>
        )}
        {list}
      </>
    )
  }
  return (
    <>
      {parts.before.trim() ? <Markdown>{parts.before}</Markdown> : null}
      {list}
      {parts.after.trim() ? <Markdown className="mt-5">{parts.after}</Markdown> : null}
    </>
  )
}
