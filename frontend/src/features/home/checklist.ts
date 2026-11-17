export type StepId = 'model' | 'source' | 'invite' | 'twoStep' | 'agent'

export interface Step {
  id: StepId
  /** Whether it is done; undefined while the API has not answered yet. */
  done: boolean | undefined
}

interface ChecklistInput {
  kind: 'personal' | 'company'
  /** The instance or the workspace has a model provider for answers. */
  modelConfigured?: boolean
  /** The workspace has at least one connected source. */
  sourceCount?: number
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
 * What it takes to set the workspace up, as real state: a model provider, a source, a teammate,
 * two-step verification and an agent. A personal workspace has nobody to invite, and a step the
 * instance cannot offer is left out rather than shown as impossible.
 */
export function buildChecklist(input: ChecklistInput): Step[] {
  const known = <T>(value: T | undefined, test: (value: T) => boolean) =>
    value === undefined ? undefined : test(value)
  const steps: Step[] = [
    { id: 'model', done: input.modelConfigured },
    { id: 'source', done: known(input.sourceCount, (count) => count > 0) },
  ]
  if (input.kind === 'company') {
    steps.push({
      id: 'invite',
      done:
        input.memberCount === undefined || input.pendingInvites === undefined
          ? undefined
          : input.memberCount > 1 || input.pendingInvites > 0,
    })
  }
  if (input.twoStepAvailable && input.hasPassword) {
    steps.push({ id: 'twoStep', done: input.twoStepEnabled })
  }
  if (input.agentsAvailable) {
    steps.push({ id: 'agent', done: known(input.agentCalls, (calls) => calls > 0) })
  }
  return steps
}

/** True once every step is known: the checklist is not drawn half-loaded, so it never flashes wrong. */
export function isSettled(steps: Step[]): steps is (Step & { done: boolean })[] {
  return steps.every((step) => step.done !== undefined)
}
