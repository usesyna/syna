/** Words of a fact worth looking for in its evidence: long enough, not filler. */
const STOP = new Set([
  'about',
  'each',
  'every',
  'than',
  'then',
  'very',
  'were',
  'would',
  'could',
  'should',
  'ogni',
  'dopo',
  'prima',
  'after',
  'also',
  'been',
  'before',
  'from',
  'have',
  'into',
  'more',
  'once',
  'only',
  'other',
  'that',
  'their',
  'there',
  'these',
  'they',
  'this',
  'what',
  'when',
  'which',
  'will',
  'with',
  'della',
  'delle',
  'dello',
  'nella',
  'nelle',
  'sono',
  'come',
  'anche',
  'questo',
  'questa',
  'quando',
])

export function keywords(text: string): string[] {
  const words = text.toLocaleLowerCase().match(/[\p{L}\p{N}][\p{L}\p{N}:.-]*[\p{L}\p{N}]/gu) ?? []
  return [...new Set(words.filter((word) => word.length >= 4 && !STOP.has(word)))]
}

export interface Segment {
  text: string
  match: boolean
}

/** Splits text into plain and matching parts, so shared words can be marked. */
export function highlight(text: string, words: string[]): Segment[] {
  if (!words.length || !text) return [{ text, match: false }]
  const escaped = words
    .sort((a, b) => b.length - a.length)
    .map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  const pattern = new RegExp(`(${escaped.join('|')})`, 'giu')
  return text
    .split(pattern)
    .filter(Boolean)
    .map((part) => ({ text: part, match: words.includes(part.toLocaleLowerCase()) }))
}
