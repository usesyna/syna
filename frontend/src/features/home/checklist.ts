import type { ConversationDetail } from '@/features/ask/api'

export type StepId =
  'project' | 'content' | 'browse' | 'model' | 'answer' | 'source' | 'invite' | 'agent'

/** What a step that cannot be done yet is waiting for. */
export type Wait = 'model' | 'modelAdmin' | 'content' | 'project' | 'indexing' | 'access'

export interface Step {
  id: StepId
  /** Optional steps stay available but do not count towards the first answer. */
  optional: boolean
  /** Set while the step cannot be done yet. */
  wait?: Wait
  /** Whether it is done; undefined while the API has not answered yet. */
  done: boolean | undefined
}

/** What the person may do in the workspace: run it, contribute to a project, or only read. */
export type Audience = 'admin' | 'editor' | 'reader'

/** The audience of a workspace role; guests do not see the guide. */
export function audienceOf(role: string | undefined): Audience | undefined {
  if (role === 'owner' || role === 'admin') return 'admin'
  if (role === 'editor') return 'editor'
  if (role === 'viewer') return 'reader'
  return undefined
}

interface ChecklistInput {
  kind: 'personal' | 'company'
  audience: Audience
  /** The instance or the workspace has a model provider for answers. */
  modelConfigured?: boolean
  /** Sources connected here, whatever their state. */
  sourceCount?: number
  /** Sources that are indexed, readable by the person and within what the model may process. */
  readySources?: number
  /** Sources still being indexed, or with nothing indexed yet. */
  indexingSources?: number
  /** Projects other than the default one that every workspace starts with. */
  extraProjects?: number
  /** The person may add pages to at least one project. */
  writableProject?: boolean
  /** The person can open at least one page that the model may process. */
  hasPages?: boolean
  /** A finished answer with a readable source was seen: not just a question asked. */
  answered?: boolean
  /** Members of the workspace, the current person included. */
  memberCount?: number
  /** Invitations waiting to be accepted. */
  pendingInvites?: number
  /** The instance offers the agent server; only administrators are guided to it. */
  agentsAvailable: boolean
  /** Calls made through the agent server by any of the person's tokens; undefined while unknown. */
  agentCalls?: number
}

/**
 * What it takes to get a first answer you can verify, as real state: a project, a first piece of
 * content, a model provider and a finished answer with a source. Connecting a source, inviting a
 * teammate and an agent follow as optional steps. A personal workspace has no team project or
 * teammate to invite, an editor only contributes where they may write, a reader only opens
 * what was shared, and a step the instance cannot offer is left out.
 */
export function buildChecklist(input: ChecklistInput): Step[] {
  const known = <T>(value: T | undefined, test: (value: T) => boolean) =>
    value === undefined ? undefined : test(value)
  const { audience } = input
  const admin = audience === 'admin'
  const company = input.kind === 'company'
  const sourceDone = known(input.sourceCount, (count) => count > 0)
  const content =
    input.hasPages === undefined || input.readySources === undefined
      ? undefined
      : input.hasPages || input.readySources > 0
  const projectDone = known(input.extraProjects, (count) => count > 0)
  const needsProject = admin && company && projectDone === false
  const contentWait: Wait | undefined =
    content !== false
      ? undefined
      : (input.indexingSources ?? 0) > 0
        ? 'indexing'
        : needsProject
          ? 'project'
          : audience === 'reader' || (audience === 'editor' && input.writableProject === false)
            ? 'access'
            : undefined
  const answerWait: Wait | undefined =
    input.modelConfigured === false
      ? admin
        ? 'model'
        : 'modelAdmin'
      : content === false
        ? 'content'
        : undefined
  const steps: Step[] = []
  if (admin && company) {
    steps.push({ id: 'project', optional: false, done: projectDone })
  }
  steps.push({
    id: audience === 'reader' ? 'browse' : 'content',
    optional: false,
    done: content,
    wait: contentWait,
  })
  // Alone, the model step only shows while there is none; with a team it stays as proof.
  if (admin && (company || input.modelConfigured !== true)) {
    steps.push({ id: 'model', optional: false, done: input.modelConfigured })
  }
  steps.push({ id: 'answer', optional: false, done: input.answered, wait: answerWait })
  if (audience !== 'reader') {
    steps.push({
      id: 'source',
      optional: true,
      done: sourceDone,
      wait: needsProject && sourceDone === false ? 'project' : undefined,
    })
  }
  if (admin && company) {
    steps.push({
      id: 'invite',
      optional: true,
      done:
        input.memberCount === undefined || input.pendingInvites === undefined
          ? undefined
          : input.memberCount > 1 || input.pendingInvites > 0,
    })
  }
  // Connecting an agent is for the people who run the workspace; readers and editors are not offered it.
  if (admin && input.agentsAvailable) {
    steps.push({ id: 'agent', optional: true, done: known(input.agentCalls, (calls) => calls > 0) })
  }
  return steps
}

/** True once every step is known: the checklist is not drawn half-loaded, so it never flashes wrong. */
export function isSettled(steps: Step[]): steps is (Step & { done: boolean })[] {
  return steps.every((step) => step.done !== undefined)
}

/**
 * Whether a conversation holds a finished answer with at least one source the person can
 * read. A question that was only asked, stopped, answered without sources, withheld or refused does not
 * count.
 */
export function hasVerifiedAnswer(conversation: Pick<ConversationDetail, 'turns'>): boolean {
  return conversation.turns.some(
    (turn) =>
      turn.outcome === 'answered' &&
      !turn.stopped &&
      !turn.withheld &&
      turn.sources.some((source) => source.state === 'available'),
  )
}

interface SourceLike {
  state: string
  level_rank: number
  health: { running: boolean; item_count: number }
}

/**
 * How many connected sources already give Ask something to read and how many are still
 * getting there. A source above the external processing ceiling (null: no ceiling) is neither:
 * the model never sees it.
 */
export function sourceReadiness(sources: SourceLike[], ceiling: number | null) {
  let ready = 0
  let indexing = 0
  for (const source of sources) {
    if (source.state !== 'active') continue
    if (ceiling !== null && source.level_rank > ceiling) continue
    if (source.health.running || source.health.item_count === 0) indexing += 1
    else ready += 1
  }
  return { ready, indexing }
}
