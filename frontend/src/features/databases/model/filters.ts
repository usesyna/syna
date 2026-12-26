import type { FilterLeaf, FilterNode, Property, PropertyType } from './types'

const TEXT_OPS = [
  'contains',
  'does_not_contain',
  'equals',
  'does_not_equal',
  'starts_with',
  'ends_with',
  'is_empty',
  'is_not_empty',
]
const NUMBER_OPS = [
  'equals',
  'does_not_equal',
  'greater_than',
  'less_than',
  'greater_than_or_equal_to',
  'less_than_or_equal_to',
  'is_empty',
  'is_not_empty',
]
const OPTION_OPS = [
  'equals',
  'does_not_equal',
  'is_any_of',
  'is_none_of',
  'is_empty',
  'is_not_empty',
]
const LIST_OPS = ['contains', 'does_not_contain', 'is_empty', 'is_not_empty']
const DATE_OPS = [
  'equals',
  'before',
  'after',
  'on_or_before',
  'on_or_after',
  'between',
  'overlaps',
  'is_within',
  'is_empty',
  'is_not_empty',
]
const COMPUTED_OPS = [
  'equals',
  'does_not_equal',
  'contains',
  'does_not_contain',
  'greater_than',
  'less_than',
  'greater_than_or_equal_to',
  'less_than_or_equal_to',
  'before',
  'after',
  'on_or_before',
  'on_or_after',
  'is_empty',
  'is_not_empty',
]

/** The operators the API accepts for each type, the most useful first. */
export const OPERATORS: Record<PropertyType, string[]> = {
  title: TEXT_OPS,
  button: [],
  pull_requests: [],
  text: TEXT_OPS,
  url: TEXT_OPS,
  email: TEXT_OPS,
  phone: TEXT_OPS,
  place: TEXT_OPS,
  number: NUMBER_OPS,
  unique_id: NUMBER_OPS,
  select: OPTION_OPS,
  status: OPTION_OPS,
  multi_select: LIST_OPS,
  person: LIST_OPS,
  relation: LIST_OPS,
  page: LIST_OPS,
  mention: LIST_OPS,
  files: ['is_empty', 'is_not_empty'],
  date: DATE_OPS,
  created_time: DATE_OPS,
  last_edited_time: DATE_OPS,
  checkbox: ['equals', 'does_not_equal'],
  created_by: ['equals', 'does_not_equal'],
  last_edited_by: ['equals', 'does_not_equal'],
  formula: COMPUTED_OPS,
  rollup: COMPUTED_OPS,
  sub_pages: ['is_not_empty', 'is_empty'],
}

export const RELATIVE_DATES = [
  'today',
  'tomorrow',
  'yesterday',
  'one_week_ago',
  'one_week_from_now',
  'one_month_ago',
  'one_month_from_now',
] as const

/** Periods a date can fall in; besides these, `past_30_days` and `next_7_days` for any number. */
export const PERIODS = [
  'this_week',
  'last_week',
  'next_week',
  'this_month',
  'last_month',
  'next_month',
  'this_year',
  'last_year',
  'next_year',
] as const
const DAY_SPAN = /^(past|next)_([1-9]\d{0,3})_days$/

export function daySpan(value: unknown): { side: 'past' | 'next'; days: number } | null {
  const match = typeof value === 'string' ? DAY_SPAN.exec(value) : null
  return match ? { side: match[1] as 'past' | 'next', days: Number(match[2]) } : null
}

/** A relation condition on the page the view is shown in, whichever that is. */
export const THIS_PAGE = 'this_page'

/** A condition on the mentions of whoever looks. */
export const MENTION_ME = '@me'

export type ValueKind =
  | 'none'
  | 'text'
  | 'number'
  | 'option'
  | 'options'
  | 'person'
  | 'relation'
  | 'page'
  | 'mention'
  | 'checkbox'
  | 'date'
  | 'dateRange'
  | 'period'
  | 'any'

export function needsValue(operator: string): boolean {
  return operator !== 'is_empty' && operator !== 'is_not_empty'
}

/** What kind of value an operator of a type compares with. */
export function valueKind(type: PropertyType, operator: string): ValueKind {
  if (!needsValue(operator)) return 'none'
  switch (type) {
    case 'title':
    case 'text':
    case 'url':
    case 'email':
    case 'phone':
    case 'place':
      return 'text'
    case 'number':
    case 'unique_id':
      return 'number'
    case 'select':
    case 'status':
      return operator === 'is_any_of' || operator === 'is_none_of' ? 'options' : 'option'
    case 'multi_select':
      return 'option'
    case 'person':
    case 'created_by':
    case 'last_edited_by':
      return 'person'
    case 'relation':
      return 'relation'
    case 'page':
      return 'page'
    case 'mention':
      return 'mention'
    case 'checkbox':
      return 'checkbox'
    case 'date':
    case 'created_time':
    case 'last_edited_time':
      if (operator === 'is_within') return 'period'
      return operator === 'between' || operator === 'overlaps' ? 'dateRange' : 'date'
    default:
      return 'any'
  }
}

/** The first condition offered when filtering by a property. */
export function defaultLeaf(prop: Property): FilterLeaf {
  const operator = OPERATORS[prop.type][0] ?? 'is_not_empty'
  return { property: prop.id, operator, value: defaultValue(valueKind(prop.type, operator)) }
}

function defaultValue(kind: ValueKind): unknown {
  switch (kind) {
    case 'checkbox':
      return true
    case 'person':
      return 'me'
    case 'mention':
      return MENTION_ME
    case 'date':
      return 'today'
    case 'dateRange':
      return ['today', 'today']
    case 'period':
      return 'this_week'
  }
}

/** A condition with the operator changed, keeping the value when it still fits. */
export function withOperator(prop: Property, leaf: FilterLeaf, operator: string): FilterLeaf {
  const before = valueKind(prop.type, leaf.operator)
  const after = valueKind(prop.type, operator)
  if (leaf.needs_repair) {
    return { property: leaf.property, operator, value: defaultValue(after) }
  }
  if (after === 'person' && (before !== after || typeof leaf.value !== 'string')) {
    return { property: leaf.property, operator, value: 'me' }
  }
  if (before === after) return { ...leaf, operator, value: leaf.value ?? defaultValue(after) }
  if (after === 'options' && before === 'option' && leaf.value !== undefined) {
    return { property: leaf.property, operator, value: [leaf.value] }
  }
  if (after === 'option' && before === 'options' && Array.isArray(leaf.value)) {
    return { property: leaf.property, operator, value: leaf.value[0] }
  }
  if (after === 'dateRange') {
    const day = before === 'date' && typeof leaf.value === 'string' ? leaf.value : 'today'
    return { property: leaf.property, operator, value: [day, day] }
  }
  if (after === 'date' && before === 'dateRange' && Array.isArray(leaf.value)) {
    return { property: leaf.property, operator, value: leaf.value[0] }
  }
  return { property: leaf.property, operator, value: defaultValue(after) }
}

export function isGroup(node: FilterNode): node is { and: FilterNode[] } | { or: FilterNode[] } {
  return 'and' in node || 'or' in node
}

export function groupChildren(node: FilterNode): FilterNode[] {
  if ('and' in node) return node.and
  if ('or' in node) return node.or
  return [node]
}

export function groupJoin(node: FilterNode): 'and' | 'or' {
  return 'or' in node ? 'or' : 'and'
}

export function makeGroup(join: 'and' | 'or', children: FilterNode[]): FilterNode {
  return join === 'and' ? { and: children } : { or: children }
}

/** Whether a condition carries what its operator needs. */
export function isComplete(leaf: FilterLeaf): boolean {
  if (!needsValue(leaf.operator)) return true
  const value = leaf.value
  if (value === undefined || value === null || value === '') return false
  if (Array.isArray(value)) return value.length > 0 && value.every((item) => item !== '')
  return typeof value !== 'number' || Number.isFinite(value)
}

/**
 * The filter the API receives: conditions still being written are left out,
 * and empty groups disappear. Saved filters keep conditions awaiting repair.
 */
export function toApiFilter(
  node: FilterNode | null,
  mode: 'query' | 'save' = 'query',
): FilterNode | null {
  if (!node) return null
  if (!isGroup(node)) {
    const keep = node.needs_repair ? mode === 'save' : isComplete(node)
    return keep ? node : null
  }
  const join = groupJoin(node)
  const children = groupChildren(node)
    .map((child) => toApiFilter(child, mode))
    .filter((child): child is FilterNode => child !== null)
  if (children.length === 0) return null
  return makeGroup(join, children)
}

/** A saved filter stays suspended while any condition awaits repair. */
export function filterNeedsRepair(node: FilterNode | null): boolean {
  if (!node) return false
  return isGroup(node) ? groupChildren(node).some(filterNeedsRepair) : node.needs_repair === true
}

/** The number of conditions in a filter tree, written or not. */
export function countLeaves(node: FilterNode | null): number {
  if (!node) return 0
  if (!isGroup(node)) return 1
  return groupChildren(node).reduce((sum, child) => sum + countLeaves(child), 0)
}

/** The filter as the builder edits it: always a top-level group. */
export function asRootGroup(node: FilterNode | null): {
  join: 'and' | 'or'
  children: FilterNode[]
} {
  if (!node) return { join: 'and', children: [] }
  if (!isGroup(node)) return { join: 'and', children: [node] }
  return { join: groupJoin(node), children: groupChildren(node) }
}

export function fromRootGroup(join: 'and' | 'or', children: FilterNode[]): FilterNode | null {
  return children.length ? makeGroup(join, children) : null
}

export interface ShownIn {
  id: string
  parentId: string | null
}

/** Whether a rollup lists what the related rows hold: it can lead from a row to this page. */
export function listsRelated(prop: Property): boolean {
  const config = prop.config as { function?: string; filter?: unknown }
  return (
    prop.type === 'rollup' &&
    (config.function === 'show_original' || config.function === 'show_unique') &&
    !config.filter
  )
}

function relatesTo(prop: Property, page: ShownIn): boolean {
  return (prop.config as { database_id?: string }).database_id === page.parentId
}

export function namesThisPage(node: FilterNode | null): boolean {
  if (!node) return false
  return isGroup(node) ? groupChildren(node).some(namesThisPage) : node.value === THIS_PAGE
}

/** Whether a filter names the page it is shown in where that can match nothing: outside a
 * page, or in one that is not a row of the related database. */
export function lacksThisPage(
  node: FilterNode | null,
  properties: Property[],
  shownIn: ShownIn | null,
): boolean {
  if (!node) return false
  if (isGroup(node)) {
    return groupChildren(node).some((child) => lacksThisPage(child, properties, shownIn))
  }
  if (node.value !== THIS_PAGE) return false
  const prop = properties.find((item) => item.id === node.property)
  if (prop && listsRelated(prop)) return !shownIn
  return prop?.type === 'relation' && (!shownIn || !relatesTo(prop, shownIn))
}

/** The leaves joined by AND at the top of a filter: the conditions every row satisfies. */
function requiredLeaves(node: FilterNode | null): FilterLeaf[] {
  if (!node) return []
  if (!isGroup(node)) return [node]
  if ('or' in node) return node.or.length === 1 ? requiredLeaves(node.or[0]!) : []
  return node.and.flatMap((child) => requiredLeaves(child))
}

/**
 * Values that a new row needs to show up in a filtered view: "Status is Done"
 * creates the row as Done. Only simple, unambiguous conditions are used.
 */
export function valuesForFilter(
  node: FilterNode | null,
  properties: Property[],
  meId: string,
  /** The page the view is shown in, and the database it is a row of. */
  shownIn?: ShownIn | null,
): Record<string, unknown> {
  const values: Record<string, unknown> = {}
  for (const leaf of requiredLeaves(toApiFilter(node))) {
    const prop = properties.find((item) => item.id === leaf.property)
    if (!prop || prop.id in values) continue
    const { operator, value } = leaf
    switch (prop.type) {
      case 'select':
      case 'status':
        if (operator === 'equals') values[prop.id] = value
        else if (operator === 'is_any_of' && Array.isArray(value) && value.length === 1) {
          values[prop.id] = value[0]
        }
        break
      case 'multi_select':
        if (operator === 'contains') values[prop.id] = [value]
        break
      case 'person':
        if (operator === 'contains') values[prop.id] = [value === 'me' ? meId : value]
        break
      case 'relation':
        if (operator === 'contains' && value === THIS_PAGE && shownIn && relatesTo(prop, shownIn)) {
          values[prop.id] = [shownIn.id]
        }
        break
      case 'checkbox':
        if (operator === 'equals') values[prop.id] = value === true
        else if (operator === 'does_not_equal') values[prop.id] = value !== true
        break
      case 'text':
      case 'url':
      case 'email':
      case 'phone':
      case 'place':
        if (operator === 'equals' && typeof value === 'string') values[prop.id] = value
        break
      case 'number':
        if (operator === 'equals' && typeof value === 'number') values[prop.id] = value
        break
      default:
        break
    }
  }
  return values
}

/**
 * A condition that keeps (or leaves out) the rows sharing a cell's value: the
 * quick filter of a cell's menu. Null when the value cannot be filtered on.
 */
export function quickFilter(prop: Property, value: unknown, exclude = false): FilterLeaf | null {
  const empty =
    value === null ||
    value === undefined ||
    value === '' ||
    (Array.isArray(value) && value.length === 0)
  if (empty) {
    if (prop.type === 'checkbox') return null
    return { property: prop.id, operator: exclude ? 'is_not_empty' : 'is_empty' }
  }
  const first = Array.isArray(value) ? value[0] : value
  switch (prop.type) {
    case 'sub_pages':
      return { property: prop.id, operator: exclude ? 'is_empty' : 'is_not_empty' }
    case 'title':
    case 'text':
    case 'url':
    case 'email':
    case 'phone':
    case 'place':
      return typeof value === 'string'
        ? { property: prop.id, operator: exclude ? 'does_not_equal' : 'equals', value }
        : null
    case 'number':
    case 'unique_id':
      return typeof value === 'number'
        ? { property: prop.id, operator: exclude ? 'does_not_equal' : 'equals', value }
        : null
    case 'select':
    case 'status':
      return { property: prop.id, operator: exclude ? 'does_not_equal' : 'equals', value }
    case 'multi_select':
    case 'person':
      return {
        property: prop.id,
        operator: exclude ? 'does_not_contain' : 'contains',
        value: first,
      }
    case 'relation':
    case 'page':
    case 'mention': {
      const id = (first as { id?: string } | undefined)?.id
      return id
        ? { property: prop.id, operator: exclude ? 'does_not_contain' : 'contains', value: id }
        : null
    }
    case 'checkbox':
      return {
        property: prop.id,
        operator: exclude ? 'does_not_equal' : 'equals',
        value: value === true,
      }
    case 'created_by':
    case 'last_edited_by':
      return { property: prop.id, operator: exclude ? 'does_not_equal' : 'equals', value }
    case 'date': {
      const start = (value as { start?: string }).start
      return start ? { property: prop.id, operator: 'equals', value: start.slice(0, 10) } : null
    }
    case 'created_time':
    case 'last_edited_time':
      return typeof value === 'string'
        ? { property: prop.id, operator: 'equals', value: value.slice(0, 10) }
        : null
    default:
      return null
  }
}

const UUID = /^[0-9a-f]{8}-?([0-9a-f]{4}-?){3}[0-9a-f]{12}$/i

/** Whether a filter value is the id of a row or a page. */
export function isRecordId(value: unknown): value is string {
  return typeof value === 'string' && UUID.test(value)
}

// What a saved condition shows in place of a row or a page the reader cannot read.
const HIDDEN_OPERANDS: Partial<Record<PropertyType, string>> = {
  relation: '(hidden row)',
  page: '(hidden page)',
  mention: '(hidden page)',
}

/**
 * Whether a condition is one of the saved view shown with a row or a page the reader
 * cannot read: the server puts the operand back, so it finds what the saved one finds.
 */
export function hidesOperand(prop: Property | undefined, leaf: FilterLeaf): boolean {
  return (
    !!prop &&
    !leaf.needs_repair &&
    OPERATORS[prop.type].includes(leaf.operator) &&
    HIDDEN_OPERANDS[prop.type] === leaf.value
  )
}
const DAY = /^\d{4}-\d{2}-\d{2}$/

function isDay(value: unknown): boolean {
  return (
    typeof value === 'string' &&
    ((RELATIVE_DATES as readonly string[]).includes(value) || DAY.test(value))
  )
}

/**
 * Whether a condition still fits its property: the operator exists for the
 * type and the value has the expected shape. The server ignores a saved
 * condition that does not fit (after a change of type, an option removed),
 * so the builder shows it as needing attention instead of pretending.
 */
export function leafFits(prop: Property | undefined, leaf: FilterLeaf): boolean {
  if (!prop || leaf.needs_repair) return false
  if (!OPERATORS[prop.type].includes(leaf.operator)) return false
  if (!isComplete(leaf)) return true
  const value = leaf.value
  const optionIds = new Set(
    ((prop.config as { options?: { id: string; name: string }[] }).options ?? []).flatMap(
      (option) => [option.id, option.name.toLocaleLowerCase()],
    ),
  )
  const isOption = (item: unknown) =>
    typeof item === 'string' && (optionIds.has(item) || optionIds.has(item.toLocaleLowerCase()))
  switch (valueKind(prop.type, leaf.operator)) {
    case 'none':
      return true
    case 'text':
      return typeof value === 'string'
    case 'number':
      return typeof value === 'number'
    case 'option':
      return isOption(value)
    case 'options':
      return Array.isArray(value) && value.every(isOption)
    case 'person':
      return value === 'me' || (typeof value === 'string' && UUID.test(value))
    case 'relation':
      return value === THIS_PAGE || (typeof value === 'string' && UUID.test(value))
    case 'page':
      return typeof value === 'string' && UUID.test(value)
    case 'mention':
      return (
        value === MENTION_ME ||
        (typeof value === 'string' && (UUID.test(value.replace(/^@/, '')) || DAY.test(value)))
      )
    case 'checkbox':
      return typeof value === 'boolean'
    case 'date':
      return isDay(value)
    case 'dateRange':
      return Array.isArray(value) && value.length === 2 && value.every(isDay)
    case 'period':
      return (PERIODS as readonly unknown[]).includes(value) || daySpan(value) !== null
    default:
      return ['string', 'number', 'boolean'].includes(typeof value)
  }
}
