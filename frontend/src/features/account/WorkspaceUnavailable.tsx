import { useMe } from '@/api/hooks'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { heldBehind } from './heldWorkspaces'
import { TwoStepRequired } from './TwoStepRequired'

/**
 * A workspace address the person cannot open: either one that waits for their two-step
 * verification, which is explained, or one that is not theirs.
 */
export function WorkspaceUnavailable({ slug }: { slug: string }) {
  const held = useMe().data?.workspaces_requiring_two_step ?? []
  const candidates = heldBehind(slug, held)
  if (candidates.length === 0) return <NotFoundPage workspace />
  return <TwoStepRequired names={candidates.map((workspace) => workspace.name)} />
}
