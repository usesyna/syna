import { isAdminRole } from '@/api/hooks'
import type { Role } from '@/api/hooks'
import type { RouteConditions, RuleSuggestion, UnroutedItem } from './api'

/** What a rule tests, as the composer offers it and the sentence says it. */
export type ClauseKind = 'labels' | 'item_types' | 'authors' | 'field' | 'text'

export interface Clause {
  kind: ClauseKind
  /** The field of the source, for a `field` clause (repository, channel...). */
  field?: string
  values: string[]
}

/** The clauses of a rule's conditions, in the order its sentence says them. */
export function clausesOf(conditions: Partial<RouteConditions>): Clause[] {
  const clauses: Clause[] = []
  for (const kind of ['labels', 'item_types', 'authors'] as const) {
    const values = conditions[kind] ?? []
    if (values.length) clauses.push({ kind, values })
  }
  for (const [field, values] of Object.entries(conditions.fields ?? {})) {
    if (values.length) clauses.push({ kind: 'field', field, values })
  }
  if (conditions.text_contains) clauses.push({ kind: 'text', values: [conditions.text_contains] })
  return clauses
}

/** Values typed as a list: "syna-*, infra" gives two, blanks and repeats dropped. */
export function splitValues(text: string): string[] {
  return [...new Set(text.split(',').map((value) => value.trim()))].filter(Boolean)
}

/** The conditions of one clause typed in the composer; none when it says nothing yet. */
export function conditionsOf(
  kind: ClauseKind,
  text: string,
  field = '',
): Partial<RouteConditions> | null {
  if (kind === 'text') {
    const value = text.trim()
    return value ? { text_contains: value } : null
  }
  const values = splitValues(text)
  if (!values.length) return null
  if (kind === 'field') {
    const name = field.trim()
    return /^[A-Za-z0-9_-]{1,64}$/.test(name) ? { fields: { [name]: values } } : null
  }
  return { [kind]: values }
}

/** One clause as the composer edits it: its kind, its field, and its values as typed. */
export interface ClauseDraft {
  kind: ClauseKind
  field: string
  text: string
}

/** The clauses of saved conditions, ready to edit; none for a rule that takes everything. */
export function draftsOf(conditions: Partial<RouteConditions>): ClauseDraft[] {
  return clausesOf(conditions).map((clause) => ({
    kind: clause.kind,
    field: clause.field ?? '',
    text: clause.values.join(', '),
  }))
}

/**
 * The conditions of every clause typed, all of which must hold: null while one says nothing
 * yet, or tests what another already does (a kind, or a field, once). No clause takes
 * everything that reaches the rule.
 */
export function conditionsFrom(drafts: ClauseDraft[]): Partial<RouteConditions> | null {
  const conditions: Partial<RouteConditions> = {}
  for (const draft of drafts) {
    const one = conditionsOf(draft.kind, draft.text, draft.field)
    if (!one) return null
    if (one.fields) {
      const fields = { ...conditions.fields }
      for (const [name, values] of Object.entries(one.fields)) {
        if (name in fields) return null
        fields[name] = values
      }
      conditions.fields = fields
      continue
    }
    for (const key of Object.keys(one) as (keyof RouteConditions)[]) {
      if (key in conditions) return null
    }
    Object.assign(conditions, one)
  }
  return conditions
}

/** The order of the rules once the one at `index` moves by `step`; null at either end. */
export function moved<T>(items: T[], index: number, step: -1 | 1): T[] | null {
  const target = index + step
  if (target < 0 || target >= items.length) return null
  const next = [...items]
  ;[next[index], next[target]] = [next[target]!, next[index]!]
  return next
}

/**
 * Where a person may point a rule: a company workspace they administer, or one where they
 * administer a project. A rule into a workspace they do not administer waits for its admins.
 */
export function ruleTargets<W extends { id: string; kind: string; role: Role }>(
  workspaces: W[],
  projectsOf: (workspaceId: string) => { role: Role }[] | undefined,
): W[] {
  return workspaces.filter(
    (workspace) =>
      workspace.kind === 'company' &&
      (isAdminRole(workspace.role) ||
        (projectsOf(workspace.id) ?? []).some((project) => isAdminRole(project.role))),
  )
}

/**
 * What sent an item where it went: the rule at `position` (from 0) in the list, else how it
 * got there; `removed` for a rule taken out since (the log forgets it), `anyRule` for one the
 * list does not show (yet).
 */
export type Route =
  | { kind: 'rule'; position: number }
  | { kind: 'anyRule' | 'default' | 'parent' | 'manual' | 'removed' }

export function routeOf(
  item: { via: 'rule' | 'default' | 'parent' | 'manual'; rule_id: string | null },
  ruleIds: string[],
): Route {
  if (item.via !== 'rule') return { kind: item.via }
  if (!item.rule_id) return { kind: 'removed' }
  const position = ruleIds.indexOf(item.rule_id)
  return position < 0 ? { kind: 'anyRule' } : { kind: 'rule', position }
}

export function routeKey(route: Route): string {
  return route.kind === 'rule' ? `rule:${route.position}` : route.kind
}

/** How many items each route took: the rules in their order, then the others. */
export function tally(routes: Route[]): { route: Route; count: number }[] {
  const counts = new Map<string, { route: Route; count: number }>()
  for (const route of routes) {
    const entry = counts.get(routeKey(route))
    if (entry) entry.count += 1
    else counts.set(routeKey(route), { route, count: 1 })
  }
  const rank = (route: Route) =>
    route.kind === 'rule'
      ? route.position
      : 1000 + ['anyRule', 'default', 'parent', 'manual', 'removed'].indexOf(route.kind)
  return [...counts.values()].sort((a, b) => rank(a.route) - rank(b.route))
}

type Place = { workspaceId: string; projectId: string }

/**
 * Where the route filed an item, when the log kept it, and whether to say where it is now:
 * because it moved since, or because where it was filed is not known.
 */
export function placeOf(item: {
  filed_workspace_id: string | null
  filed_project_id: string | null
  project_id: string
}): { filed: Place | null; now: boolean } {
  if (!item.filed_workspace_id || !item.filed_project_id) return { filed: null, now: true }
  return {
    filed: { workspaceId: item.filed_workspace_id, projectId: item.filed_project_id },
    now: item.filed_project_id !== item.project_id,
  }
}

function literal(value: string): boolean {
  return !value.includes('*') && !value.includes(',')
}

/** A new rule filled in beforehand: from an item that waits, or from a suggestion. */
export interface RuleSeed {
  key: string
  conditions: Partial<RouteConditions>
  workspaceId?: string
  projectId?: string
  /** The lowest level to start from: the composer rises to the project's level if higher. */
  levelRank?: number
}

/**
 * A rule that takes items like this one: those sharing the first field of the source that
 * groups it (its repository, its channel...), else those of its type; filed where its
 * suggestion says, or in the workspace where it waits, never below the lowest level the
 * item may be filed at.
 */
export function seedOf(item: UnroutedItem): RuleSeed {
  const { suggestion } = item
  // The field the suggestion rests on, else the first one a rule can test for its value
  // alone: `*` would stand for any text, a comma for a second value.
  const [field, value] =
    suggestion && literal(suggestion.value)
      ? [suggestion.field, suggestion.value]
      : (Object.entries(item.fields).find(([, text]) => literal(text)) ?? [])
  return {
    key: `item:${item.id}`,
    conditions:
      field && value && literal(value)
        ? { fields: { [field]: [value] } }
        : { item_types: [item.type] },
    workspaceId: suggestion?.workspace_id ?? item.workspace_id,
    projectId: suggestion?.project_id,
    levelRank: Math.max(suggestion?.level_rank ?? 0, item.min_level_rank),
  }
}

export function seedOfSuggestion(found: RuleSuggestion): RuleSeed {
  const { suggestion } = found
  return {
    key: `suggestion:${suggestion.field}:${suggestion.value}`,
    conditions: found.conditions,
    workspaceId: suggestion.workspace_id,
    projectId: suggestion.project_id,
    levelRank: suggestion.level_rank,
  }
}

/**
 * The level a rule is saved at: the one picked, as it is; otherwise the first level at or
 * above both the project's own and the one asked for beforehand (by a suggestion, by the
 * item it is made from).
 */
export function ruleLevel(
  levels: { rank: number }[],
  projectLevel: number | undefined,
  levelRank: number | null,
  picked: boolean,
): number | undefined {
  if (picked) return levelRank ?? projectLevel
  if (projectLevel === undefined) return undefined
  const floor = Math.max(levelRank ?? 0, projectLevel)
  return levels.find((level) => level.rank >= floor)?.rank ?? floor
}
