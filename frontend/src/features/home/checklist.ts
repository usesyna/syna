import type { ConversationDetail } from '@/features/ask/api'

export type StepId =
  'project' | 'content' | 'browse' | 'shared' | 'model' | 'answer' | 'source' | 'invite' | 'agent'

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
  /** The person can read at least one indexed item within what the model may process. */
  readableItems?: boolean
  /** The person wrote something here: a note, a page or a whiteboard. Asked of editors only. */
  wroteContent?: boolean
  /** A reader went to look at the projects they can open. */
  browsed?: boolean
  /** A reader opened a page or a database that was shared with them. */
  opened?: boolean
  /** Sources on their first sync, with nothing indexed yet. */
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
 * teammate to invite, an editor only contributes where they may write, a reader browses the
 * projects, opens what was shared and asks, and a step the instance cannot offer is left out.
 */
export function buildChecklist(input: ChecklistInput): Step[] {
  const known = <T>(value: T | undefined, test: (value: T) => boolean) =>
    value === undefined ? undefined : test(value)
  const { audience } = input
  const admin = audience === 'admin'
  const company = input.kind === 'company'
  const sourceDone = known(input.sourceCount, (count) => count > 0)
  // What the model can read, whoever put it there: either proof settles it, and it stays unknown
  // only while neither has shown that there is content and one of them could still say so.
  const available =
    input.hasPages === true || input.readableItems === true
      ? true
      : input.hasPages === undefined || input.readableItems === undefined
        ? undefined
        : false
  // A reader's step is looking at it; an editor's is adding their own; whoever runs the workspace,
  // alone or with a team, has content once the workspace has some, whoever wrote it.
  const content =
    available === undefined
      ? undefined
      : audience === 'reader'
        ? input.browsed === true
        : audience === 'editor'
          ? input.wroteContent
          : available
  const projectDone = known(input.extraProjects, (count) => count > 0)
  const needsProject = admin && company && projectDone === false
  // A reader may always open what was shared: the processing ceiling only limits the answers.
  const contentWait: Wait | undefined =
    content === undefined || content || audience === 'reader'
      ? undefined
      : needsProject
        ? 'project'
        : audience === 'editor' && input.writableProject === false
          ? 'access'
          : undefined
  const answerWait: Wait | undefined =
    input.modelConfigured === false
      ? admin
        ? 'model'
        : 'modelAdmin'
      : available === false
        ? (input.indexingSources ?? 0) > 0
          ? 'indexing'
          : 'content'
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
  if (audience === 'reader') {
    steps.push({
      id: 'shared',
      optional: false,
      done: content === undefined ? undefined : input.opened === true,
    })
  }
  // The model stays listed once ready: it is a step of the guide, ticked.
  if (admin) {
    steps.push({ id: 'model', optional: false, done: input.modelConfigured })
  }
  steps.push({ id: 'answer', optional: false, done: input.answered, wait: answerWait })
  // Someone using Syna alone is not offered sources: the guide is four steps, not five.
  if (audience === 'editor' || (admin && company)) {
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
  // Null for an instance connection without a default project: its rules set the levels.
  level_rank: number | null
  health: { running: boolean; item_count: number }
}

/**
 * How many connected sources are on their first sync, with nothing indexed yet. A refresh of a
 * source that already has items, or a sync that finished empty, is not waiting for anything. A
 * source above the external processing ceiling (null: no ceiling) is never counted: the model
 * never sees it. What can be read is told by the items themselves, not by the sources.
 */
export function indexingSources(sources: SourceLike[], ceiling: number | null): number {
  return sources.filter(
    (source) =>
      source.state === 'active' &&
      (ceiling === null || (source.level_rank !== null && source.level_rank <= ceiling)) &&
      source.health.running &&
      source.health.item_count === 0,
  ).length
}
