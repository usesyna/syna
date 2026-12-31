import type { TFunction } from 'i18next'
import type { Schemas } from '@/api/client'
import type { Property } from './types'

/** Who a rule lets move a row; ``hidden``: somebody the reader does not know of. */
export type RuleHolder =
  | { kind: 'user'; id: string | null; hidden?: true }
  | { kind: 'group'; id: string }
  | { kind: 'admins' }
  | { kind: 'creator' }
  | { kind: 'person'; property_id: string }
  | { kind: 'all'; of: RuleHolder[] }

/** What a rule writes with the change: a value, or something known as it is made. */
export interface RuleWrite {
  property_id: string
  value?: unknown
  source?: string
  hidden?: true
}

/** A move of a status: where it starts, where it leads, and what it asks for. */
export interface StatusRule {
  /** Without one: a rule not saved yet. */
  id?: string
  name: string
  /** Ids of options, ``none`` for a row without a status; null for any. */
  from: string[] | null
  to: string
  /** Only the rows with one of these options. */
  when: { property_id: string; option_ids: string[] } | null
  who: RuleHolder[]
  required: string[]
  set: RuleWrite[]
}

export type StatusMove = Schemas['DatabaseStatusMove']

/** In ``from``: a row without a status, as a new one is. */
export const NO_STATUS = 'none'
export const MAX_RULES = 500

export function rulesOf(prop: Pick<Property, 'type' | 'config'> | undefined): StatusRule[] {
  if (prop?.type !== 'status') return []
  return (prop.config as { rules?: StatusRule[] }).rules ?? []
}

/** The settings of a status as they are saved when its rules did not change: the server keeps
 * the rules it has, without the options that are gone. */
export function withoutRules(config: Record<string, unknown>): Record<string, unknown> {
  const rest = { ...config }
  delete rest.rules
  return rest
}

/** What a move of one or more rows to an option comes to. */
export interface OptionMove {
  /** How many of the rows may go there; those already there are not among them. */
  allowed: number
  total: number
  /** Of one that may go there, or of one that may not when none does; none: no rule leads there. */
  move?: StatusMove
}

/** Whether no rule is about a row: then it goes anywhere, also to no status. */
function isFree(moves: StatusMove[], options: number): boolean {
  return (
    moves.length >= options - 1 &&
    moves.every((move) => move.state === 'allowed' && move.rule_id === null)
  )
}

/** What the server says of taking these rows to an option, or to no status. */
export function moveOf(
  prop: Property,
  rows: { id: string; value: unknown }[],
  moves: Record<string, StatusMove[]> | null | undefined,
  optionId: string | null,
): OptionMove {
  if (!moves) return { allowed: rows.length, total: rows.length }
  const options = ((prop.config.options as unknown[] | undefined) ?? []).length
  let allowed = 0
  let good: StatusMove | undefined
  let bad: StatusMove | undefined
  const others = rows.filter((row) => (row.value ?? null) !== optionId)
  for (const { id } of others) {
    const own = (moves[id] ?? []).filter((move) => move.property_id === prop.id)
    if (optionId === null) {
      if (isFree(own, options)) allowed += 1
      continue
    }
    const move = own.find((item) => item.option_id === optionId)
    if (move?.state === 'allowed') {
      allowed += 1
      good ??= move
    } else bad ??= move
  }
  return { allowed, total: others.length, move: allowed ? good : bad }
}

type T = TFunction<'databases'>

/** Why a status does not go there, in a sentence that says what to do. */
export function refusalText(
  move: StatusMove | undefined,
  prop: Property,
  names: RuleNames,
  t: T,
): string {
  const rule = rulesOf(prop).find((item) => item.id === move?.rule_id)
  if (move?.state === 'incomplete') {
    const missing = move.missing.map((id) => names.property(id) ?? t('moves.someProperty'))
    return t('moves.fillIn', { names: names.list(missing), count: missing.length })
  }
  if (move?.state === 'not_yours') {
    return rule?.who.length
      ? t('moves.onlyFor', { who: whoText(rule.who, names, t) })
      : t('moves.notYours')
  }
  return t('moves.noRule')
}

/** Whether a rule names somebody the reader does not know of: the server keeps who may make
 * the move, and what it writes, as they are. */
export function namesHidden(rule: StatusRule): boolean {
  const away = (one: RuleHolder): boolean =>
    one.kind === 'all' ? one.of.some(away) : one.kind === 'user' && Boolean(one.hidden)
  return rule.who.some(away) || rule.set.some((entry) => entry.hidden)
}

export interface RuleNames {
  property: (id: string) => string | undefined
  person: (id: string) => string | undefined
  group: (id: string) => string | undefined
  /** "Sara, Luca or Marta" */
  either: (words: string[]) => string
  /** "Due and Assignee" */
  list: (words: string[]) => string
}

/** Who a rule is for: "the admins of the project or who is in Assignee". */
export function whoText(who: RuleHolder[], names: RuleNames, t: T): string {
  return names.either(who.map((one) => holderText(one, names, t)))
}

export function holderText(one: RuleHolder, names: RuleNames, t: T): string {
  switch (one.kind) {
    case 'user':
      return (one.id && names.person(one.id)) || t('moves.who.someone')
    case 'group': {
      const name = names.group(one.id)
      return name ? t('moves.who.group', { name }) : t('moves.who.someGroup')
    }
    case 'person':
      return t('moves.who.person', {
        name: names.property(one.property_id) ?? t('moves.someProperty'),
      })
    case 'all':
      return t('moves.who.all', {
        names: names.list(one.of.map((item) => holderText(item, names, t))),
      })
    default:
      return t(`moves.who.${one.kind}`)
  }
}
