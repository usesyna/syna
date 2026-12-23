/** What a text was and what it becomes, on the same lines: matching words around the change
 * stay readable. */
export function InlineChange({ before, after }: { before: string; after: string }) {
  const oldWords = before.split(/(\s+)/)
  const newWords = after.split(/(\s+)/)
  const shared = Math.min(oldWords.length, newWords.length)
  let start = 0
  while (start < shared && oldWords[start] === newWords[start]) start++
  let end = 0
  while (end < shared - start && oldWords.at(-1 - end) === newWords.at(-1 - end)) end++
  const removed = oldWords.slice(start, oldWords.length - end).join('')
  const added = newWords.slice(start, newWords.length - end).join('')
  return (
    <>
      {oldWords.slice(0, start).join('')}
      {removed ? <del className="rounded-xs bg-danger-soft text-danger-text">{removed}</del> : null}
      {added ? (
        <ins className="rounded-xs bg-success-soft text-success-text no-underline">{added}</ins>
      ) : null}
      {oldWords.slice(oldWords.length - end).join('')}
    </>
  )
}
