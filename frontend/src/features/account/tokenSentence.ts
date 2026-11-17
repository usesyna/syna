import type { TFunction } from 'i18next'

/** What a token reaches, resolved to names a person reads. */
export interface TokenShape {
  readOnly: boolean
  /** The workspace by name; null for a token that reaches all of its owner's workspaces. */
  workspace: string | null
  /** The projects it is limited to by name; null for every project. Empty names when unknown. */
  projects: string[] | null
  /** How many projects it is limited to, when their names are not known. */
  projectCount?: number
  /** The highest level it can see, by name; null up to its owner's own clearance. */
  level: string | null
  conversations: boolean
}

interface TokenLike {
  read_only: boolean
  workspace_id: string | null
  project_ids: string[] | null
  max_level_rank: number | null
  include_conversations: boolean
}

interface Lookups {
  workspaceName?: string
  projects?: { id: string; name: string }[]
  levelName?: string
}

/** The shape of a token as the API returns it, with the names looked up by the caller. */
export function shapeOf(token: TokenLike, lookups: Lookups, unknownWorkspace: string): TokenShape {
  const projects = token.project_ids
    ? token.project_ids.flatMap((id) => {
        const found = lookups.projects?.find((project) => project.id === id)
        return found ? [found.name] : []
      })
    : null
  return {
    readOnly: token.read_only,
    workspace: token.workspace_id === null ? null : (lookups.workspaceName ?? unknownWorkspace),
    projects,
    projectCount: token.project_ids?.length,
    level:
      token.max_level_rank === null ? null : (lookups.levelName ?? String(token.max_level_rank)),
    conversations: token.include_conversations,
  }
}

function list(names: string[], language: string): string {
  return new Intl.ListFormat(language, { style: 'long', type: 'conjunction' }).format(names)
}

/**
 * One sentence on what a token reaches and whether it can write, for the list of tokens:
 * "Reads in Acme, only the projects Atlas and Orbit, up to Internal. Can't change anything."
 */
export function tokenSentence(
  shape: TokenShape,
  t: TFunction<'account'>,
  language: string,
): string {
  const where =
    shape.workspace === null
      ? t('sentence.everywhere')
      : t('sentence.in', { workspace: shape.workspace })
  const limits: string[] = []
  if (shape.projects !== null) {
    // A project the owner can no longer see has no name here: say how many it is limited to.
    const known = shape.projects.length > 0 && shape.projects.length === (shape.projectCount ?? 0)
    limits.push(
      known
        ? t('sentence.projects', {
            count: shape.projects.length,
            names: list(shape.projects, language),
          })
        : t('sentence.projectsCount', { count: shape.projectCount ?? shape.projects.length }),
    )
  }
  if (shape.level !== null) limits.push(t('sentence.level', { level: shape.level }))
  const main = t(shape.readOnly ? 'sentence.read' : 'sentence.write', {
    where,
    limits: limits.map((limit) => `, ${limit}`).join(''),
  })
  return `${main} ${t(shape.conversations ? 'sentence.withConversations' : 'sentence.noConversations')}`
}

/** Keys under `review.` in the account namespace. */
export type ReviewKey =
  | 'can.readEverywhere'
  | 'can.readIn'
  | 'can.onlyProjects'
  | 'can.ask'
  | 'can.write'
  | 'can.conversations'
  | 'cannot.beyondYou'
  | 'cannot.admin'
  | 'cannot.manage'
  | 'cannot.changeAnything'
  | 'cannot.deleteOrShare'
  | 'cannot.otherWorkspaces'
  | 'cannot.aboveLevel'
  | 'cannot.conversations'

export interface ReviewLine {
  key: ReviewKey
  params?: Record<string, string | number>
}

export interface Review {
  can: ReviewLine[]
  cannot: ReviewLine[]
}

/**
 * What a token will and will not be able to do, in the order a person weighs it.
 * `names` are the project names, already joined into a phrase.
 */
export function tokenReview(shape: TokenShape, names: string): Review {
  const can: ReviewLine[] = [
    shape.workspace === null
      ? { key: 'can.readEverywhere' }
      : { key: 'can.readIn', params: { workspace: shape.workspace } },
  ]
  if (shape.projects !== null) {
    can.push({
      key: 'can.onlyProjects',
      params: { count: shape.projectCount ?? shape.projects.length, names },
    })
  }
  can.push({ key: 'can.ask' })
  if (!shape.readOnly) can.push({ key: 'can.write' })
  if (shape.conversations) can.push({ key: 'can.conversations' })

  // With conversations it does learn who is in the ones it reads: only the list of members stays out.
  const cannot: ReviewLine[] = [
    { key: 'cannot.beyondYou' },
    { key: shape.conversations ? 'cannot.manage' : 'cannot.admin' },
  ]
  cannot.push({ key: shape.readOnly ? 'cannot.changeAnything' : 'cannot.deleteOrShare' })
  if (shape.workspace !== null) cannot.push({ key: 'cannot.otherWorkspaces' })
  if (shape.level !== null)
    cannot.push({ key: 'cannot.aboveLevel', params: { level: shape.level } })
  if (!shape.conversations) cannot.push({ key: 'cannot.conversations' })
  return { can, cannot }
}
