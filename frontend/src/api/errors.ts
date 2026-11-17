import type { TFunction } from 'i18next'
import i18n from '@/i18n'
import { ApiError } from './client'

/*
 * The API answers errors with an English sentence in `detail` and no stable
 * code, so known cases are recognised by the start of that sentence. Anything
 * else falls back to a message for its status code.
 */
const KNOWN_DETAILS: [prefix: string, key: ErrorKey][] = [
  ['Invalid email or password', 'invalidCredentials'],
  ['Too many failed sign-in attempts', 'throttled'],
  ['Invalid setup token', 'invalidSetupToken'],
  ['The instance is already set up', 'alreadySetUp'],
  ['This account is deactivated', 'deactivated'],
  ['Accounts are created by invitation', 'inviteOnly'],
  ['An account with this email already exists', 'accountExists'],
  ['Invite not found or no longer valid', 'inviteInvalid'],
  ['This invite was sent to a different email address', 'inviteWrongAccount'],
  ['You are already a member of this workspace', 'alreadyMember'],
  ['This user is already a member', 'inviteeAlreadyMember'],
  ['A personal workspace cannot have other members', 'personalNoMembers'],
  ['This slug is already in use', 'slugTaken'],
  ['Only instance admins can create workspaces', 'workspaceCreationRestricted'],
  ['You cannot assign a confidentiality level above your own clearance', 'levelAboveClearance'],
  ['You cannot grant a clearance above your own', 'clearanceAboveOwn'],
  ['Only an owner can grant the owner role', 'ownerOnly'],
  ['The expiry must be in the future', 'expiryInPast'],
  ['This endpoint requires a browser session', 'browserOnly'],
  ['The last owner of a workspace cannot be', 'lastOwner'],
  ['Only an owner can modify an owner', 'ownerOnlyModify'],
  ['You cannot grant the owner role', 'ownerAboveClearance'],
  ['A level with this rank already exists', 'levelRankTaken'],
  ['A level with this name already exists', 'levelNameTaken'],
  ['This user is already a member of the project', 'alreadyProjectMember'],
  ['This user is not a member of the workspace', 'notWorkspaceMember'],
  ['The instance must keep one active instance admin', 'lastInstanceAdmin'],
  ['Embeddings come from an OpenAI-compatible provider', 'embeddingProvider'],
  ['No failed job has this id', 'jobNotFailed'],
]

type ErrorKey =
  | 'network'
  | 'sessionEnded'
  | 'forbidden'
  | 'notFound'
  | 'conflict'
  | 'invalid'
  | 'server'
  | 'unknown'
  | 'invalidCredentials'
  | 'throttled'
  | 'invalidSetupToken'
  | 'alreadySetUp'
  | 'deactivated'
  | 'inviteOnly'
  | 'accountExists'
  | 'inviteInvalid'
  | 'inviteWrongAccount'
  | 'alreadyMember'
  | 'inviteeAlreadyMember'
  | 'personalNoMembers'
  | 'slugTaken'
  | 'workspaceCreationRestricted'
  | 'levelAboveClearance'
  | 'clearanceAboveOwn'
  | 'ownerOnly'
  | 'expiryInPast'
  | 'browserOnly'
  | 'lastOwner'
  | 'ownerOnlyModify'
  | 'ownerAboveClearance'
  | 'levelRankTaken'
  | 'levelNameTaken'
  | 'alreadyProjectMember'
  | 'notWorkspaceMember'
  | 'lastInstanceAdmin'
  | 'embeddingProvider'
  | 'jobNotFailed'

function keyForStatus(status: number): ErrorKey {
  if (status === 0) return 'network'
  if (status === 401) return 'sessionEnded'
  if (status === 403) return 'forbidden'
  if (status === 404) return 'notFound'
  if (status === 409) return 'conflict'
  if (status === 422) return 'invalid'
  if (status === 429) return 'throttled'
  if (status >= 500) return 'server'
  return 'unknown'
}

export function errorKey(error: unknown): ErrorKey {
  if (!(error instanceof ApiError)) return 'unknown'
  const { detail } = error
  const known = detail ? KNOWN_DETAILS.find(([prefix]) => detail.startsWith(prefix)) : undefined
  return known?.[1] ?? keyForStatus(error.status)
}

/**
 * A plain-language sentence for an error: what happened and what to do next.
 * Uses the current language unless a translation function is given.
 */
export function errorMessage(error: unknown, t: TFunction<'common'> = i18n.t): string {
  const key = errorKey(error)
  if (key === 'throttled') {
    const seconds = error instanceof ApiError ? error.retryAfter : null
    if (seconds) {
      return t('errors.throttledFor', { count: Math.max(1, Math.ceil(seconds / 60)) })
    }
  }
  return t(`errors.${key}`)
}
