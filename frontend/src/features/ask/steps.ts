/** The tools the assistant called in agent mode, as a person reads them. */

export interface StepView {
  tool: string
  /** What the tool does, in English, from the server: shown when the tool is not known here. */
  label: string
  /** Null while the tool runs. */
  outcome: string | null
}

export type StepKind = 'search' | 'read' | 'list' | 'propose' | 'other'

const KINDS: Record<string, StepKind> = {
  search: 'search',
  search_messages: 'search',
  find_related: 'search',
  get_backlinks: 'search',
  get_memory_item: 'read',
  get_page: 'read',
  get_previous_answer: 'read',
  get_page_revision: 'read',
  get_database: 'read',
  get_row: 'read',
  get_whiteboard: 'read',
  read_conversation: 'read',
  read_thread: 'read',
  get_message: 'read',
  list_workspaces: 'list',
  list_projects: 'list',
  list_pages: 'list',
  list_trash: 'list',
  list_page_revisions: 'list',
  recent_changes: 'list',
  list_databases: 'list',
  map_databases: 'list',
  query_database: 'list',
  calculate_database: 'list',
  show_rows: 'list',
  list_whiteboards: 'list',
  list_conversations: 'list',
  list_mentions: 'list',
  list_my_threads: 'list',
  list_my_tasks: 'list',
  list_my_pages: 'list',
  list_favourites: 'list',
  create_page: 'propose',
  update_page: 'propose',
  add_fact: 'propose',
  create_note: 'propose',
  create_rows: 'propose',
  update_row: 'propose',
  update_rows: 'propose',
  create_view: 'propose',
  create_whiteboard: 'propose',
  add_whiteboard_elements: 'propose',
  add_whiteboard_diagram: 'propose',
  post_message: 'propose',
  trash_page: 'propose',
  trash_rows: 'propose',
  trash_whiteboard: 'propose',
  add_favourite: 'propose',
  remove_favourite: 'propose',
  reorder_favourites: 'propose',
  remember_about_me: 'propose',
}

/** The tools with a label of their own in the translations. */
export const KNOWN_TOOLS = Object.keys(KINDS)

export function stepKind(tool: string): StepKind {
  return KINDS[tool] ?? 'other'
}

/** How many steps of each kind, in the order the summary names them. */
export function stepCounts(steps: StepView[]): [StepKind, number][] {
  const counts = new Map<StepKind, number>()
  for (const step of steps) {
    const kind = stepKind(step.tool)
    // A write that was refused proposed nothing.
    if (kind === 'propose' && step.outcome !== null && step.outcome !== 'proposed') continue
    counts.set(kind, (counts.get(kind) ?? 0) + 1)
  }
  const order: StepKind[] = ['search', 'read', 'list', 'propose', 'other']
  return order.flatMap((kind) => (counts.has(kind) ? [[kind, counts.get(kind)!]] : []))
}

/** Whether a step ended without what it was for: refused, left out or over a limit. */
export function stepFell(step: StepView): boolean {
  return step.outcome !== null && step.outcome !== 'ok' && step.outcome !== 'proposed'
}
