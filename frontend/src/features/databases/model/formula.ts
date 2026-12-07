/** The functions of the formula language (backend syna.databases.formula), with their arguments. */
export const FORMULA_FUNCTIONS: Record<string, string> = {
  if: 'if(condition, then, else)',
  and: 'and(a, b, …)',
  or: 'or(a, b, …)',
  not: 'not(value)',
  concat: 'concat(a, b, …)',
  length: 'length(text or list)',
  contains: 'contains(text, part)',
  lower: 'lower(text)',
  upper: 'upper(text)',
  replace: 'replace(text, old, new)',
  round: 'round(number, digits)',
  floor: 'floor(number)',
  ceil: 'ceil(number)',
  abs: 'abs(number)',
  min: 'min(a, b, …)',
  max: 'max(a, b, …)',
  now: 'now()',
  today: 'today()',
  dateAdd: 'dateAdd(date, amount, "days")',
  dateBetween: 'dateBetween(date, date, "days")',
  formatDate: 'formatDate(date, "YYYY-MM-DD")',
  empty: 'empty(value)',
  toNumber: 'toNumber(value)',
  format: 'format(value)',
  map: 'map(list, current…)',
  filter: 'filter(list, condition)',
  find: 'find(list, condition)',
  some: 'some(list, condition)',
  every: 'every(list, condition)',
  sort: 'sort(list, value)',
  reverse: 'reverse(list)',
  first: 'first(list)',
  last: 'last(list)',
  at: 'at(list, position)',
  slice: 'slice(list, start, end)',
  join: 'join(list, ", ")',
  unique: 'unique(list)',
  flat: 'flat(list)',
  sum: 'sum(list or numbers)',
  average: 'average(list or numbers)',
}

/** Functions that read a list first: offered first after a dot, as in prop("Tags").join(", "). */
const LIST_FUNCTIONS = new Set([
  'map',
  'filter',
  'find',
  'some',
  'every',
  'sort',
  'reverse',
  'first',
  'last',
  'at',
  'slice',
  'join',
  'unique',
  'flat',
  'sum',
  'average',
  'min',
  'max',
  'length',
  'contains',
])
const NO_ARGUMENTS = new Set(['now', 'today'])

export interface FormulaToken {
  kind: 'prop' | 'name' | 'none'
  /** What is typed so far. */
  text: string
  /** Where the replacement starts. */
  start: number
  /** Whether the name follows a dot, as a method of what comes before. */
  method?: boolean
  /** Whether the caret is in the item argument of map(), filter()…, where current is set. */
  item?: boolean
}

const ITEM_FUNCTIONS = new Set(['map', 'filter', 'find', 'some', 'every', 'sort'])

/** Where the end of ``before`` stands: inside text, and inside an item argument. */
function scan(before: string): { inText: boolean; item: boolean } {
  const open: { name: string; method: boolean; argument: number }[] = []
  let quote: string | null = null
  for (let index = 0; index < before.length; index++) {
    const char = before[index]!
    if (quote) {
      if (char === '\\') index++
      else if (char === quote) quote = null
    } else if (char === '"' || char === "'") {
      quote = char
    } else if (char === '(' || char === '[') {
      const call = char === '(' ? /(\.\s*)?([A-Za-z_]\w*)\s*$/.exec(before.slice(0, index)) : null
      open.push({ name: call?.[2] ?? '', method: Boolean(call?.[1]), argument: 0 })
    } else if (char === ')' || char === ']') {
      open.pop()
    } else if (char === ',' && open.length) {
      open[open.length - 1]!.argument++
    }
  }
  const item = open.some(
    (call) => ITEM_FUNCTIONS.has(call.name) && call.argument + Number(call.method) === 1,
  )
  return { inText: quote !== null, item }
}

/** The word being typed at the caret: a property name inside prop("…"), or a name. */
export function tokenAt(source: string, caret: number): FormulaToken {
  const before = source.slice(0, caret)
  const inProp = /(\.\s*)?prop\(\s*(["'])([^"']*)$/.exec(before)
  if (inProp && !scan(before.slice(0, inProp.index)).inText) {
    // current.prop("…") names a property of a related row, not of this database.
    if (inProp[1]) return { kind: 'none', text: '', start: caret }
    return { kind: 'prop', text: inProp[3]!, start: caret - inProp[3]!.length - 1 }
  }
  const name = /(\.\s*)?([A-Za-z_][A-Za-z0-9_]*)?$/.exec(before)
  const state = name && (name[1] || name[2]) ? scan(before.slice(0, name.index)) : null
  if (name && state && !state.inText) {
    // A dot after a value, not the decimal point of a number: after digits, only once a
    // name follows the dot right away, as in 2.abs().
    const receiver = before.slice(0, name.index).trimEnd()
    const method =
      Boolean(name[1]) &&
      (/[)\]"']$|[A-Za-z_]\w*$/.test(receiver) ||
        (name[1] === '.' &&
          Boolean(name[2]) &&
          /(?:^|[^\w.])(?:\d+(?:\.\d*)?|\.\d+)$/.test(receiver)))
    if (name[2] || method) {
      const text = name[2] ?? ''
      return {
        kind: 'name',
        text,
        start: caret - text.length,
        ...(method && { method }),
        ...(state.item && { item: true }),
      }
    }
  }
  return { kind: 'none', text: '', start: caret }
}

export interface Completion {
  kind: 'property' | 'function'
  label: string
  detail: string
  insert: string
  /** How far back from the end of the insertion the caret goes, inside parentheses. */
  caretBack?: number
}

const quote = (name: string) => name.replace(/\\/g, '\\\\').replace(/"/g, '\\"')

export interface CompletionLabels {
  property: string
  /** The item inside map(), filter() and the other list functions. */
  current: string
  /** The position of that item. */
  index: string
  /** A property of a related row, read with current.prop("Name"). */
  rowProperty: string
}

/** Suggestions for the token at the caret, the closest matches first. */
export function formulaCompletions(
  token: FormulaToken,
  propertyNames: string[],
  labels: CompletionLabels,
): Completion[] {
  if (token.kind === 'none') return []
  const typed = token.text.toLocaleLowerCase()
  const rank = (label: string) => {
    const lower = label.toLocaleLowerCase()
    return lower.startsWith(typed) ? 0 : lower.includes(typed) ? 1 : 2
  }
  const properties = propertyNames
    .filter((name) => rank(name) < 2)
    .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b))
  if (token.kind === 'prop') {
    return properties.slice(0, 8).map((name) => ({
      kind: 'property',
      label: name,
      detail: labels.property,
      insert: `"${quote(name)}")`,
    }))
  }
  if (!typed && !token.method) return []
  const matches = (name: string) =>
    name.toLocaleLowerCase().startsWith(typed) && name !== token.text
  const functions = Object.entries(FORMULA_FUNCTIONS)
    .filter(([name]) => matches(name) && !(token.method && NO_ARGUMENTS.has(name)))
    .sort(([a], [b]) =>
      token.method ? Number(LIST_FUNCTIONS.has(b)) - Number(LIST_FUNCTIONS.has(a)) : 0,
    )
    .map<Completion>(([name, signature]) => ({
      kind: 'function',
      label: name,
      detail: signature,
      insert: `${name}()`,
      caretBack: NO_ARGUMENTS.has(name) ? 0 : 1,
    }))
  if (token.method) {
    const prop: Completion[] = matches('prop')
      ? [
          {
            kind: 'function',
            label: 'prop',
            detail: labels.rowProperty,
            insert: 'prop("")',
            caretBack: 2,
          },
        ]
      : []
    return [...prop, ...functions].slice(0, 8)
  }
  const variables = (token.item ? (['current', 'index'] as const) : [])
    .filter(matches)
    .map<Completion>((name) => ({
      kind: 'function',
      label: name,
      detail: labels[name],
      insert: name,
    }))
  const props = properties.slice(0, 5).map<Completion>((name) => ({
    kind: 'property',
    label: `prop("${name}")`,
    detail: labels.property,
    insert: `prop("${quote(name)}")`,
  }))
  return [...functions, ...variables, ...props].slice(0, 8)
}
