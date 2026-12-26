import type {
  AgentCreate,
  AgentDetail,
  AgentEvent,
  AgentModel,
  AgentSave,
  AgentTemplate,
} from './api'

/** The whole of an agent as it is now, to save it with one thing changed. */
export function saveOf(agent: AgentDetail, change: Partial<AgentSave> = {}): AgentSave {
  const setup = agent.setup!
  const readable = setup.read_projects.map((project) => project.id)
  const next: AgentSave = {
    name: agent.name,
    description: agent.description,
    avatar: agent.avatar,
    instructions: setup.instructions,
    read_project_ids: readable,
    write_project_ids: setup.write_project_ids,
    max_level_rank: setup.max_level_rank,
    abilities: setup.abilities,
    schedule: setup.schedule,
    event: setup.event,
    on_mention: agent.on_mention,
    model: setup.model,
    monthly_budget_usd: setup.monthly_budget_usd,
    max_actions: setup.max_actions,
    ...change,
  }
  // It writes only where it reads.
  next.write_project_ids = (next.write_project_ids ?? []).filter((id) =>
    next.read_project_ids.includes(id),
  )
  return next
}

/** A new agent: off, writing nowhere, up to the level chosen, from an example or from nothing. */
export function draftOf(
  who: Pick<AgentCreate, 'name' | 'instructions' | 'read_project_ids'>,
  template: AgentTemplate | undefined,
  {
    level,
    timeZone,
    language,
  }: { level: number; timeZone: string; language: AgentCreate['language'] },
): AgentCreate {
  return {
    ...who,
    template: template?.key ?? null,
    language,
    description: template?.description ?? '',
    avatar: template?.avatar ?? '',
    write_project_ids: [],
    max_level_rank: level,
    abilities: template?.abilities ?? ['pages', 'databases'],
    schedule: template?.schedule ? { ...template.schedule, time_zone: timeZone } : null,
    event: null,
    on_mention: false,
    monthly_budget_usd: template?.monthly_budget_usd ?? '5',
    max_actions: template?.max_actions ?? 10,
  }
}

/** Turning a write on brings the reading it needs; turning a reading off takes its write away. */
const NEEDS = {
  write_pages: 'pages',
  write_rows: 'databases',
  post_messages: 'conversations',
} as const

type Abilities = NonNullable<AgentSave['abilities']>

export function toggleAbility(now: Abilities, ability: Abilities[number], on: boolean): Abilities {
  const next = new Set(now)
  if (on) {
    next.add(ability)
    if (ability in NEEDS) next.add(NEEDS[ability as keyof typeof NEEDS])
  } else {
    next.delete(ability)
    for (const [write, read] of Object.entries(NEEDS))
      if (read === ability) next.delete(write as Abilities[number])
  }
  return [...next]
}

/** How the prices of the smaller model compare with the usual one's, for what is read and what
    is written alike; null when they do not agree or one is not known. */
export function priceHint(
  usual: AgentModel,
  fast: AgentModel,
): { is: 'lower'; times: number } | { is: 'little' | 'same' | 'higher' } | null {
  const pairs = [
    [usual.input_usd, fast.input_usd],
    [usual.output_usd, fast.output_usd],
  ]
  const ratios = pairs.map(([more, less]) => (more && less ? Number(more) / Number(less) : NaN))
  const least = Math.min(...ratios)
  const most = Math.max(...ratios)
  if (Number.isNaN(least)) return null
  // Rounded down: never more than it is.
  if (least >= 2) return { is: 'lower', times: Math.floor(least + 1e-6) }
  if (least > 1) return { is: 'little' }
  if (most < 1) return { is: 'higher' }
  return least === 1 && most === 1 ? { is: 'same' } : null
}

/** What an event listens to: the id of its page, database or project. */
export function eventTarget(event: AgentEvent): string {
  if (event.type === 'page_changed') return event.page_id
  return event.type === 'item_added' ? event.project_id : event.database_id
}

/** The numbers of the sources in an answer, as links to them; a source out of reach is a number. */
export function linkedAnswer(answer: string, hrefs: Map<number, string>): string {
  return answer.replace(/\[(\d+(?:\s*,\s*\d+)*)\](?!\()/g, (_, numbers: string) =>
    numbers
      .split(',')
      .map((number) => {
        const href = hrefs.get(Number(number))
        return href ? `[\\[${number.trim()}\\]](${href})` : `\\[${number.trim()}\\]`
      })
      .join(' '),
  )
}
