import type { Schemas } from '@/api/client'

type Setup = Schemas['FormFieldSettings']
type Condition = Schemas['FormCondition']
type Conditional = { id: string; default: unknown; show_when?: Condition | null }

/** The types whose answer can show another field. */
const SOURCE_TYPES = new Set(['select', 'multi_select', 'status', 'checkbox'])

function meets(condition: Condition, answer: unknown): boolean {
  const given = Array.isArray(answer) ? answer : [answer]
  return given.some((value) => condition.values.includes(String(value)))
}

/**
 * The fields the answers so far show, as the server decides when it receives them: a field
 * that is not shown has no answer, so what depends on it is not shown either.
 */
export function shownFields<F extends Conditional>(
  fields: F[],
  values: Record<string, unknown>,
): F[] {
  const answers: Record<string, unknown> = {}
  return fields.filter((field) => {
    const { show_when: condition } = field
    if (condition && !meets(condition, answers[condition.property_id])) return false
    answers[field.id] = Object.hasOwn(values, field.id) ? values[field.id] : field.default
    return true
  })
}

/** The fields before this one that can decide whether it is shown. */
export function conditionSources(fields: Setup[], index: number): Setup[] {
  return fields
    .slice(0, index)
    .filter((field) => !field.hidden && SOURCE_TYPES.has(field.property_type))
}

/** Drops the conditions the order, the visibility or the choices no longer allow. */
export function keepValidConditions(fields: Setup[]): Setup[] {
  return fields.map((field, index) => {
    const condition = field.show_when
    if (!condition) return field
    const source = conditionSources(fields, index).find(
      (item) => item.property_id === condition.property_id,
    )
    const offered =
      source?.property_type === 'checkbox' ? ['true', 'false'] : (source?.option_ids ?? [])
    const values = condition.values.filter((value) => offered.includes(value))
    if (field.hidden || !values.length) return { ...field, show_when: null }
    return values.length === condition.values.length
      ? field
      : { ...field, show_when: { ...condition, values } }
  })
}
