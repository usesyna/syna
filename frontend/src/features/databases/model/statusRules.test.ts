import { beforeAll, expect, it } from 'vitest'
import i18n from '@/i18n'
import { moveOf, namesHidden, refusalText, whoText, withoutRules } from './statusRules'
import type { RuleNames, StatusMove, StatusRule } from './statusRules'
import type { Property } from './types'

const rule = (patch: Partial<StatusRule>): StatusRule => ({
  id: 'send',
  name: 'Send to review',
  from: ['todo'],
  to: 'review',
  when: null,
  who: [],
  required: [],
  set: [],
  ...patch,
})
const status = (rules: StatusRule[]) =>
  ({
    id: 'status',
    name: 'Status',
    type: 'status',
    deleted_at: null,
    config: {
      options: ['todo', 'review', 'done'].map((id) => ({ id, name: id, color: 'gray' })),
      rules,
    },
  }) as unknown as Property
const move = (option_id: string, patch: Partial<StatusMove> = {}): StatusMove => ({
  property_id: 'status',
  option_id,
  state: 'allowed',
  rule_id: 'send',
  rule: 'Send to review',
  missing: [],
  ...patch,
})
const names: RuleNames = {
  property: (id) => ({ due: 'Due', owner: 'Owner' })[id],
  person: (id) => (id === 'sara' ? 'Sara' : undefined),
  group: (id) => (id === 'qa' ? 'QA' : undefined),
  either: (words) => words.join(' or '),
  list: (words) => words.join(' and '),
}
const t = i18n.getFixedT('en', 'databases')

beforeAll(() => i18n.changeLanguage('en'))

it('counts the rows that may go there, without those already there', () => {
  const prop = status([rule({})])
  const rows = [
    { id: 'a', value: 'todo' },
    { id: 'b', value: 'done' },
    { id: 'c', value: 'review' },
  ]
  const moves = { a: [move('review')], b: [], c: [] }
  expect(moveOf(prop, rows, moves, 'review')).toEqual({
    allowed: 1,
    total: 2,
    move: moves.a[0],
  })
  expect(moveOf(prop, rows, moves, 'done')).toEqual({ allowed: 0, total: 2, move: undefined })
  // Without rules the server answers nothing: every change is allowed.
  expect(moveOf(prop, rows, null, 'done')).toEqual({ allowed: 3, total: 3 })
})

it('leaves a row without a status only when no rule is about it', () => {
  const prop = status([rule({})])
  const row = [{ id: 'a', value: 'todo' }]
  const free = [
    move('review', { rule_id: null, rule: null }),
    move('done', { rule_id: null, rule: null }),
  ]
  expect(moveOf(prop, row, { a: free }, null).allowed).toBe(1)
  expect(moveOf(prop, row, { a: [move('review')] }, null).allowed).toBe(0)
})

it('says why a move is refused, and what to do', () => {
  const prop = status([rule({ who: [{ kind: 'group', id: 'qa' }, { kind: 'admins' }] })])
  expect(
    refusalText(move('review', { state: 'incomplete', missing: ['due', 'gone'] }), prop, names, t),
  ).toBe('Fill in Due and a property that is gone first')
  expect(refusalText(move('review', { state: 'not_yours' }), prop, names, t)).toBe(
    'Only for the group QA or the admins of the project',
  )
  expect(refusalText(undefined, prop, names, t)).toBe('No move leads there from here')
})

it('never names somebody the reader does not know of', () => {
  const hidden = rule({ who: [{ kind: 'user', id: null, hidden: true }] })
  expect(whoText(hidden.who, names, t)).toBe("someone you don't know of")
  expect(namesHidden(hidden)).toBe(true)
  expect(namesHidden(rule({ who: [{ kind: 'all', of: hidden.who }] }))).toBe(true)
  expect(namesHidden(rule({ who: [{ kind: 'user', id: 'sara' }] }))).toBe(false)
})

it('saves other settings without the rules, so that the server keeps its own', () => {
  const { config } = status([rule({})])
  expect(withoutRules(config)).toEqual({ options: config.options })
  expect(config).toHaveProperty('rules')
})
