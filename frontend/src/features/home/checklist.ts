export type StepId = 'invite' | 'source' | 'page' | 'ask'

export interface Step {
  id: StepId
  /** Known to be done. Steps the API cannot report on yet stay open. */
  done: boolean
}

interface ChecklistInput {
  kind: 'personal' | 'company'
  /** Owners and admins can invite people. */
  canInvite: boolean
  /** Members of the workspace, the current person included; undefined while unknown. */
  memberCount?: number
  /** Invitations waiting to be accepted; undefined while unknown. */
  pendingInvites?: number
}

/**
 * The first steps towards a useful answer, adapted to the workspace: a personal
 * workspace has nobody to invite, and only admins can invite in a company one.
 */
export function buildChecklist({
  kind,
  canInvite,
  memberCount,
  pendingInvites,
}: ChecklistInput): Step[] {
  const steps: Step[] = []
  if (kind === 'company' && canInvite) {
    steps.push({ id: 'invite', done: (memberCount ?? 0) > 1 || (pendingInvites ?? 0) > 0 })
  }
  // Sources, pages and chat have no API yet: their steps cannot be completed.
  steps.push({ id: 'source', done: false }, { id: 'page', done: false }, { id: 'ask', done: false })
  return steps
}
