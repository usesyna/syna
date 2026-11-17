import { useEffect, useLayoutEffect, useRef } from 'react'
import type { RefObject } from 'react'
import { Turn } from './Turn'
import type { TurnContext, TurnView } from './Turn'

// How close to the end still counts as reading the newest words.
const FOLLOW_SLACK = 72

/**
 * The questions and answers of a conversation. It does not scroll by itself:
 * it lives in whatever scrolls around it, the sheet on the Ask screen or a
 * docked panel beside a page, with the composer pinned below it.
 */
export function Thread({ views, context }: { views: TurnView[]; context: TurnContext }) {
  return (
    <div className="grid gap-12">
      {views.map((view, index) => (
        <div key={view.key} className={index ? 'border-t border-border pt-10' : undefined}>
          <Turn view={view} context={context} />
        </div>
      ))}
    </div>
  )
}

/**
 * Keeps the newest words in view while an answer is written, in the element
 * that scrolls the thread, and stops as soon as the person scrolls up to read;
 * scrolling back to the end follows again. `progress` changes whenever the
 * thread grows. Returns whether it is following, for callers that move the
 * scroll position themselves.
 */
export function useFollowAnswer(
  scroller: HTMLElement | null,
  progress: string,
): RefObject<boolean> {
  const followingRef = useRef(true)

  useEffect(() => {
    if (!scroller) return
    const onScroll = () => {
      followingRef.current =
        scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < FOLLOW_SLACK
    }
    scroller.addEventListener('scroll', onScroll, { passive: true })
    return () => scroller.removeEventListener('scroll', onScroll)
  }, [scroller])

  useLayoutEffect(() => {
    if (scroller && followingRef.current) scroller.scrollTo({ top: scroller.scrollHeight })
  }, [scroller, progress])

  return followingRef
}
