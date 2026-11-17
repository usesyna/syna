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
}

export interface FormulaToken {
  kind: 'prop' | 'name' | 'none'
  /** What is typed so far. */
  text: string
  /** Where the replacement starts. */
  start: number
}

/** The word being typed at the caret: a property name inside prop("…"), or a name. */
export function tokenAt(source: string, caret: number): FormulaToken {
  const before = source.slice(0, caret)
  const inProp = /prop\(\s*(["'])([^"']*)$/.exec(before)
  if (inProp) {
    return { kind: 'prop', text: inProp[2]!, start: caret - inProp[2]!.length - 1 }
  }
  const name = /[A-Za-z_][A-Za-z0-9_]*$/.exec(before)
  if (name) {
    // Not inside a string literal: count the quotes before it.
    const quotes = (before.slice(0, name.index).match(/"/g) ?? []).length
    if (quotes % 2 === 0) return { kind: 'name', text: name[0], start: name.index }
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

/** Suggestions for the token at the caret, the closest matches first. */
export function formulaCompletions(
  token: FormulaToken,
  propertyNames: string[],
  propertyLabel: string,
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
      detail: propertyLabel,
      insert: `"${quote(name)}")`,
    }))
  }
  if (!typed) return []
  const functions = Object.entries(FORMULA_FUNCTIONS)
    .filter(([name]) => name.toLocaleLowerCase().startsWith(typed) && name !== token.text)
    .map<Completion>(([name, signature]) => ({
      kind: 'function',
      label: name,
      detail: signature,
      insert: name === 'now' || name === 'today' ? `${name}()` : `${name}()`,
      caretBack: name === 'now' || name === 'today' ? 0 : 1,
    }))
  const props = properties.slice(0, 5).map<Completion>((name) => ({
    kind: 'property',
    label: `prop("${name}")`,
    detail: propertyLabel,
    insert: `prop("${quote(name)}")`,
  }))
  return [...functions, ...props].slice(0, 8)
}
