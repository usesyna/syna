import { onSessionCleared } from '@/api/session'
import { inApp } from '@/lib/server'

/*
 * What this person surely wrote of a value that holds words of others too, as a title someone
 * else began: noted letter by letter while a field is written in, in the app alone. When the
 * server does not take the value, that part is theirs to keep (keepText in waiting.ts).
 */

interface Field {
  value: string
  /** Which letters are of this person. */
  own: boolean[]
  /** It was empty when it was opened: nothing of others was ever in it. */
  fresh: boolean
}

const FIELDS =
  'textarea, input:not([type]), input[type=text], input[type=url], input[type=email], input[type=tel]'
const TYPED = new Set([
  'insertText',
  'insertCompositionText',
  'insertReplacementText',
  'insertFromDictation',
  'insertLineBreak',
])
// Longer ones would slow each letter down.
const LONGEST = 100_000
// A save may fail when more was typed already: the last values are remembered, not only the last.
const LAST = 50

let fields = new WeakMap<object, Field>()
let last: { value: string; typed: string }[] = []

const plain = (text: string) => text.replace(/\s/g, ' ')

/** What is known of a field. A value that came from elsewhere is of nobody known. */
function known(field: object, value: string): Field {
  const before = fields.get(field)
  if (before && plain(before.value) === plain(value)) return before
  const next = { value, own: Array<boolean>(value.length).fill(false), fresh: value === '' }
  fields.set(field, next)
  return next
}

/** Notes one edit of a field. `typed`: it is of the keyboard, and not pasted or undone. */
export function noteTyping(field: object, before: string, after: string, typed: boolean): void {
  if (!inApp || after.length > LONGEST || before.length > LONGEST) return
  const { own, fresh } = known(field, before)
  const most = Math.min(before.length, after.length)
  let start = 0
  while (start < most && before[start] === after[start]) start += 1
  let end = 0
  while (end < most - start && before.at(-1 - end) === after.at(-1 - end)) end += 1
  const inserted = Array<boolean>(after.length - start - end).fill(typed || fresh)
  const now = {
    value: after,
    own: [...own.slice(0, start), ...inserted, ...own.slice(before.length - end)],
    fresh,
  }
  fields.set(field, now)
  last = [...last.slice(1 - LAST), { value: after.trim(), typed: ownOf(now) }]
}

function ownOf({ value, own }: Field): string {
  let all = ''
  let apart = false
  for (let index = 0; index < value.length; index += 1) {
    if (own[index]) {
      if (apart && all) all += ' … '
      all += value[index]!
    }
    apart = !own[index]
  }
  return all.trim()
}

/** What this person surely typed of a value; null when it was not written in a field here. */
export function typedIn(value: string): string | null {
  return last.findLast((one) => one.value === value.trim())?.typed ?? null
}

type Input = HTMLInputElement | HTMLTextAreaElement
const inputOf = ({ target }: Event) =>
  target instanceof Element && target.matches(FIELDS) ? (target as Input) : null

if (inApp) {
  window.addEventListener(
    'beforeinput',
    (event) => {
      const field = inputOf(event)
      if (field) known(field, field.value)
    },
    true,
  )
  window.addEventListener(
    'input',
    (event) => {
      const field = inputOf(event)
      const before = field && fields.get(field)
      if (!field || !before) return
      const type = event instanceof InputEvent ? event.inputType : ''
      noteTyping(field, before.value, field.value, TYPED.has(type))
    },
    true,
  )
  onSessionCleared(() => {
    fields = new WeakMap()
    last = []
  })
}
