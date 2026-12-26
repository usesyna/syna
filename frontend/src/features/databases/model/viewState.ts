import type { AskRequest, ShownRows } from '@/features/ask/api'
import {
  countLeaves,
  filterNeedsRepair,
  hidesOperand,
  isComplete,
  leafFits,
  toApiFilter,
  namesThisPage,
} from './filters'
import type {
  FilterNode,
  GroupKey,
  Property,
  QueryGroup,
  Sort,
  ViewConfig,
  GroupDatesBy,
} from './types'
import { datesByOf } from './groups'
import { GROUPABLE_TYPES, NOT_SORTABLE } from './types'

/**
 * Changes to the filter, the sorts or the grouping that are not saved in the
 * view yet. They live in the URL, so that a link shows the same rows and a
 * reload keeps them, until someone saves them for everyone or resets them.
 */
export interface Adhoc {
  filter?: FilterNode | null
  filterRevision?: number
  schemaVersion?: number
  sorts?: Sort[]
  group_by?: string | null
}

export interface FilterDraftContext {
  filterRevision: number
  schemaVersion: number
  properties: Property[]
}

export function isAdhocEmpty(adhoc: Adhoc): boolean {
  return adhoc.filter === undefined && adhoc.sorts === undefined && adhoc.group_by === undefined
}

function toBase64Url(text: string): string {
  const bytes = new TextEncoder().encode(text)
  let binary = ''
  for (const byte of bytes) binary += String.fromCharCode(byte)
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

function fromBase64Url(text: string): string {
  const padded = text.replace(/-/g, '+').replace(/_/g, '/')
  const binary = atob(padded + '='.repeat((4 - (padded.length % 4)) % 4))
  return new TextDecoder().decode(Uint8Array.from(binary, (char) => char.charCodeAt(0)))
}

export function encodeAdhoc(adhoc: Adhoc): string | null {
  return isAdhocEmpty(adhoc) ? null : toBase64Url(JSON.stringify(adhoc))
}

export function decodeAdhoc(text: string | null): Adhoc {
  if (!text) return {}
  try {
    const value = JSON.parse(fromBase64Url(text)) as unknown
    if (!value || typeof value !== 'object') return {}
    const { filter, filterRevision, schemaVersion, sorts, group_by } = value as Record<
      string,
      unknown
    >
    const adhoc: Adhoc = {}
    if (filter === null || isFilterTree(filter)) {
      adhoc.filter = filter
      if (
        typeof filterRevision === 'number' &&
        Number.isSafeInteger(filterRevision) &&
        filterRevision >= 0
      ) {
        adhoc.filterRevision = filterRevision
      }
      if (
        typeof schemaVersion === 'number' &&
        Number.isSafeInteger(schemaVersion) &&
        schemaVersion >= 0
      ) {
        adhoc.schemaVersion = schemaVersion
      }
    }
    if (Array.isArray(sorts)) adhoc.sorts = sorts as Sort[]
    if (group_by === null || typeof group_by === 'string') adhoc.group_by = group_by
    return adhoc
  } catch {
    return {}
  }
}

function isFilterTree(value: unknown, depth = 0): value is FilterNode {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const node = value as Record<string, unknown>
  if ('and' in node || 'or' in node) {
    const children = node.and ?? node.or
    return (
      depth < 3 &&
      Object.keys(node).length === 1 &&
      Array.isArray(children) &&
      children.every((child) => isFilterTree(child, depth + 1))
    )
  }
  return typeof node.property === 'string' && typeof node.operator === 'string'
}

function validLegacyFilter(node: FilterNode | null, properties: Property[]): boolean {
  if (node === null) return true
  if ('and' in node) return node.and.every((child) => validLegacyFilter(child, properties))
  if ('or' in node) return node.or.every((child) => validLegacyFilter(child, properties))
  return (
    isComplete(node) &&
    leafFits(
      properties.find((prop) => prop.id === node.property),
      node,
    )
  )
}

export function needsFilterReview(adhoc: Adhoc): boolean {
  return adhoc.filter !== undefined && adhoc.schemaVersion === undefined
}

/** The configuration the rows are shown with: the saved view, with the unsaved changes on top. */
export function effectiveConfig(config: ViewConfig, adhoc: Adhoc): ViewConfig {
  return {
    ...config,
    filter: adhoc.filter !== undefined ? adhoc.filter : config.filter,
    sorts: adhoc.sorts ?? config.sorts,
    group_by: adhoc.group_by !== undefined ? adhoc.group_by : config.group_by,
  }
}

/** Drops from the unsaved changes what equals the saved view, so that "Reset" only shows when needed. */
export function normalizeAdhoc(
  config: ViewConfig,
  adhoc: Adhoc,
  context: FilterDraftContext,
): Adhoc {
  const next: Adhoc = {}
  const { filterRevision, schemaVersion, properties } = context
  if (
    adhoc.filter !== undefined &&
    (needsFilterReview(adhoc)
      ? (adhoc.filterRevision === undefined || adhoc.filterRevision === filterRevision) &&
        countLeaves(adhoc.filter) <= 50 &&
        validLegacyFilter(adhoc.filter, properties)
      : adhoc.filterRevision === filterRevision && adhoc.schemaVersion === schemaVersion) &&
    !sameJson(adhoc.filter, config.filter)
  ) {
    next.filter = adhoc.filter
    if (adhoc.filterRevision !== undefined) next.filterRevision = adhoc.filterRevision
    if (adhoc.schemaVersion !== undefined) next.schemaVersion = adhoc.schemaVersion
  }
  if (adhoc.sorts !== undefined && !sameJson(adhoc.sorts, config.sorts)) next.sorts = adhoc.sorts
  if (adhoc.group_by !== undefined && adhoc.group_by !== config.group_by) {
    next.group_by = adhoc.group_by
  }
  return next
}

export function updateAdhoc(
  config: ViewConfig,
  encoded: string | null,
  patch: Adhoc,
  context: FilterDraftContext,
): string | null {
  const current = normalizeAdhoc(config, decodeAdhoc(encoded), context)
  const merged = { ...current, ...patch }
  if (patch.filter !== undefined) {
    merged.filterRevision = context.filterRevision
    merged.schemaVersion = context.schemaVersion
  }
  return encodeAdhoc(normalizeAdhoc(config, merged, context))
}

export function hasIncompleteRepair(config: ViewConfig, adhoc: Adhoc): boolean {
  return (
    filterNeedsRepair(config.filter) &&
    adhoc.filter != null &&
    countLeaves(adhoc.filter) !== countLeaves(toApiFilter(adhoc.filter, 'save'))
  )
}

/** What "Save for everyone" writes from the current draft. */
export function adhocPatch(
  config: ViewConfig,
  encoded: string | null,
  context: FilterDraftContext,
): Partial<ViewConfig> | null {
  const adhoc = normalizeAdhoc(config, decodeAdhoc(encoded), context)
  if (isAdhocEmpty(adhoc) || needsFilterReview(adhoc) || hasIncompleteRepair(config, adhoc))
    return null
  return {
    ...(adhoc.filter !== undefined ? { filter: toApiFilter(adhoc.filter, 'save') } : {}),
    ...(adhoc.sorts !== undefined ? { sorts: adhoc.sorts } : {}),
    ...(adhoc.group_by !== undefined ? { group_by: adhoc.group_by } : {}),
  }
}

function sameJson(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

export interface QuerySpec {
  filter?: FilterNode | null
  /** Conditions on top of the filter, which can be at its limits: of the page, of a range. */
  narrow?: FilterNode[]
  sorts: Sort[]
  group_by: string | null
  /** Only when the groups are dates. */
  group_dates_by?: GroupDatesBy
  /** Only the rows in one group of another property: a lane, or the sub-items of a row. */
  within?: { property: string; key: GroupKey; dates_by?: GroupDatesBy }
  /** Only the rows that are not sub-items, through this relation, of another row found. */
  roots_by?: string
  search: string
  /**
   * The view the rows are read for. When it is set, `filter` takes the place of the
   * view's own for this query (`filter_mode: "replace"`), so what is shown while a
   * filter is only being tried is exactly what saving it would give.
   */
  view_id?: string
  filter_revision?: number
  filter_suspended?: true
  /** The page the view is shown in, when its filter names it. */
  page_id?: string
}

/**
 * The query sent for a configuration. Conditions on deleted properties and
 * sorts that the API refuses are left out, so a stale view still loads.
 */
export function querySpec(
  config: ViewConfig,
  properties: Property[],
  search: string,
  viewId: string,
  filterRevision: number,
  suspended = false,
  pageId?: string,
): QuerySpec {
  const known = new Map(properties.map((prop) => [prop.id, prop]))
  const prune = (node: FilterNode | null): FilterNode | null => {
    if (!node) return null
    if ('and' in node)
      return { and: node.and.map(prune).filter((child): child is FilterNode => !!child) }
    if ('or' in node)
      return { or: node.or.map(prune).filter((child): child is FilterNode => !!child) }
    // A condition that no longer fits its property is left out, as the server does; one
    // shown with a hidden row or page is kept for the server to evaluate as saved.
    const prop = known.get(node.property)
    return leafFits(prop, node) || hidesOperand(prop, node) ? node : null
  }
  const groupProp = config.group_by ? known.get(config.group_by) : undefined
  const datesBy = datesByOf(groupProp, config)
  return {
    ...(suspended ? { filter_suspended: true } : { filter: toApiFilter(prune(config.filter)) }),
    sorts: config.sorts.filter((sort) => {
      const prop = known.get(sort.property)
      return prop && !NOT_SORTABLE.has(prop.type)
    }),
    group_by: groupProp && GROUPABLE_TYPES.has(groupProp.type) ? groupProp.id : null,
    ...(datesBy ? { group_dates_by: datesBy } : {}),
    search: search.trim(),
    view_id: viewId,
    filter_revision: filterRevision,
    ...(pageId && namesThisPage(config.filter) ? { page_id: pageId } : {}),
  }
}

/**
 * What a question asked beside the table takes with it: the parts of the view changed on this
 * screen and not saved, as the table runs them. The others are read from the view.
 */
export function unsavedView(
  adhoc: Adhoc,
  spec: QuerySpec,
): NonNullable<AskRequest['database']>['unsaved'] | undefined {
  if (isAdhocEmpty(adhoc)) return undefined
  return {
    ...(adhoc.filter !== undefined && 'filter' in spec
      ? { filter: spec.filter as Record<string, unknown> | null }
      : {}),
    ...(adhoc.sorts !== undefined ? { sorts: spec.sorts?.map((sort) => ({ ...sort })) } : {}),
    ...(adhoc.group_by !== undefined ? { group_by: spec.group_by } : {}),
  }
}

/**
 * The unsaved changes that put the rows an answer showed in the table: those the question was
 * asked with, under what the answer changed.
 */
export function shownView(shown: ShownRows): Adhoc {
  const unsaved = (shown.unsaved ?? {}) as Pick<Adhoc, 'filter' | 'sorts' | 'group_by'>
  const patch: Adhoc = { ...unsaved }
  if (shown.changes.includes('filter')) patch.filter = (shown.filter ?? null) as FilterNode | null
  if (shown.changes.includes('sorts')) patch.sorts = shown.sorts as unknown as Sort[]
  if (shown.changes.includes('group_by')) patch.group_by = shown.group_by ?? null
  if (patch.filter && 'property' in patch.filter) patch.filter = { and: [patch.filter] }
  return patch
}

/** The groups in the order of the view, with those it hides marked. */
export function orderGroups(groups: QueryGroup[], config: ViewConfig): QueryGroup[] {
  const order = config.group_order
  const position = (key: GroupKey) => {
    const index = order.indexOf(key)
    return index === -1 ? order.length : index
  }
  const hidden = new Set(config.hidden_groups)
  return groups
    .map((group, index) => ({ group, index }))
    .sort((a, b) => position(a.group.key) - position(b.group.key) || a.index - b.index)
    .map(({ group }) => ({ ...group, hidden: hidden.has(group.key) }))
    .filter(
      (group) =>
        group.count > 0 ||
        (group.key === null ? config.show_empty_no_value : !config.hide_empty_groups),
    )
}

/** The properties a view shows, in its order; the title always comes first. */
export function visibleProperties(properties: Property[], config: ViewConfig): Property[] {
  const title = properties.find((prop) => prop.type === 'title')
  const rest = properties.filter((prop) => prop.type !== 'title')
  if (!config.visible_properties) return title ? [title, ...rest] : rest
  const byId = new Map(rest.map((prop) => [prop.id, prop]))
  const shown = config.visible_properties
    .map((id) => byId.get(id))
    .filter((prop): prop is Property => prop !== undefined)
  return title ? [title, ...shown] : shown
}
