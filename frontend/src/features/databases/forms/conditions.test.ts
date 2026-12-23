import { expect, it } from 'vitest'
import { keepValidConditions, shownFields } from './conditions'

const field = (id: string, show_when: { property_id: string; values: string[] } | null = null) => ({
  id,
  default: null as unknown,
  show_when,
})

it('shows a field for the answers its condition names, and what depends on it with it', () => {
  const fields = [
    field('kind'),
    field('urgent', { property_id: 'kind', values: ['bug'] }),
    field('why', { property_id: 'urgent', values: ['true'] }),
  ]
  const shown = (values: Record<string, unknown>) => shownFields(fields, values).map((f) => f.id)
  expect(shown({})).toEqual(['kind'])
  expect(shown({ kind: 'bug' })).toEqual(['kind', 'urgent'])
  expect(shown({ kind: ['idea', 'bug'], urgent: true })).toEqual(['kind', 'urgent', 'why'])
  // The answer to a field that went away no longer counts.
  expect(shown({ kind: 'idea', urgent: true })).toEqual(['kind'])
})

it('drops a condition when its field moves after, is hidden or no longer offers the answer', () => {
  const setup = (property_id: string, patch = {}) => ({
    property_id,
    property_type: 'select' as const,
    label: '',
    help_text: '',
    required: false,
    hidden: false,
    default: null,
    option_ids: ['a', 'b'],
    show_when: null,
    ...patch,
  })
  const source = setup('kind')
  const target = setup('more', { show_when: { property_id: 'kind', values: ['a', 'b'] } })
  const condition = (fields: ReturnType<typeof setup>[]) =>
    keepValidConditions(fields).find((f) => f.property_id === 'more')?.show_when
  expect(condition([source, target])).toEqual({ property_id: 'kind', values: ['a', 'b'] })
  expect(condition([target, source])).toBeNull()
  expect(condition([{ ...source, hidden: true }, target])).toBeNull()
  expect(condition([{ ...source, option_ids: ['b'] }, target])?.values).toEqual(['b'])
})
