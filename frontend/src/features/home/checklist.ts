export type StepId =
  'project' | 'content' | 'model' | 'answer' | 'source' | 'invite' | 'twoStep' | 'agent'

/** What a step that cannot be done yet is waiting for. */
export type Wait = 'model' | 'content'

export interface Step {
  id: StepId
  /** Optional steps stay available but do not count towards the first answer. */
  optional: boolean
  /** Set while the step cannot be done yet. */
  wait?: Wait
  /** Whether it is done; undefined while the API has not answered yet. */
  done: boolean | undefined
}

interface ChecklistInput {
  kind: 'personal' | 'company'
  /** The instance or the workspace has a model provider for answers. */
  modelConfigured?: boolean
  /** The workspace has at least one connected source. */
  sourceCount?: number
  /** Projects other than the default one that every workspace starts with. */
  extraProjects?: number
  /** The workspace has at least one page. */
  hasPages?: boolean
  /** Ask conversations the person started here. */
  conversations?: number
  /** Members of the workspace, the current person included. */
  memberCount?: number
  /** Invitations waiting to be accepted. */
  pendingInvites?: number
  /** The person signs in with a password, so two-step verification applies to them. */
  hasPassword: boolean
  twoStepEnabled: boolean
  /** The instance offers two-step verification and the agent server. */
  twoStepAvailable: boolean
  agentsAvailable: boolean
  /** Calls made through the agent server by any of the person's tokens; undefined while unknown. */
  agentCalls?: number
}

/**
 * What it takes to get a first answer you can verify, as real state: a project, a first piece of
 * content, a model provider and the question itself. Connecting a source, inviting a teammate,
 * two-step verification and an agent follow as optional steps. A personal workspace has no team
 * project or teammate to invite, and a step the instance cannot offer is left out.
 */
export function buildChecklist(input: ChecklistInput): Step[] {
  const known = <T>(value: T | undefined, test: (value: T) => boolean) =>
    value === undefined ? undefined : test(value)
  const company = input.kind === 'company'
  const sourceDone = known(input.sourceCount, (count) => count > 0)
  const content =
    input.hasPages === undefined || sourceDone === undefined
      ? undefined
      : input.hasPages || sourceDone
  const wait: Wait | undefined =
    input.modelConfigured === false ? 'model' : content === false ? 'content' : undefined
  const steps: Step[] = []
  if (company) {
    steps.push({
      id: 'project',
      optional: false,
      done: known(input.extraProjects, (count) => count > 0),
    })
  }
  steps.push({ id: 'content', optional: false, done: content })
  // Alone, the model step only shows while there is none; with a team it stays as proof.
  if (company || input.modelConfigured !== true) {
    steps.push({ id: 'model', optional: false, done: input.modelConfigured })
  }
  steps.push({
    id: 'answer',
    optional: false,
    done: known(input.conversations, (count) => count > 0),
    wait,
  })
  steps.push({ id: 'source', optional: true, done: sourceDone })
  if (company) {
    steps.push({
      id: 'invite',
      optional: true,
      done:
        input.memberCount === undefined || input.pendingInvites === undefined
          ? undefined
          : input.memberCount > 1 || input.pendingInvites > 0,
    })
  }
  if (input.twoStepAvailable && input.hasPassword) {
    steps.push({ id: 'twoStep', optional: true, done: input.twoStepEnabled })
  }
  if (input.agentsAvailable) {
    steps.push({ id: 'agent', optional: true, done: known(input.agentCalls, (calls) => calls > 0) })
  }
  return steps
}

/** True once every step is known: the checklist is not drawn half-loaded, so it never flashes wrong. */
export function isSettled(steps: Step[]): steps is (Step & { done: boolean })[] {
  return steps.every((step) => step.done !== undefined)
}
