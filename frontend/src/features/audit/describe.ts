import type { TFunction } from 'i18next'
import type { Schemas } from '@/api/client'
import type { Writer } from './groupWrites'
import labels from './locales/en.json'

export type AuditEvent = Schemas['AuditEventOut']

/** Names the describer needs from the workspace: levels, projects and roles. */
export interface DescribeContext {
  levelName: (rank: number) => string
  /** Undefined when the project is gone or out of reach. */
  projectName: (id: string) => string | undefined
  /**
   * The name of a conversation, which the log no longer carries: the screen asks for it.
   * A placeholder while it loads or when the reader can no longer open the conversation.
   */
  conversationName: (id: string) => string
}

/** What the screen of a log knows; the names of conversations are added by the log itself. */
export type LogContext = Omit<DescribeContext, 'conversationName'>

type Meta = Record<string, unknown>
type Change = { from?: unknown; to?: unknown }

function text(value: unknown): string {
  return typeof value === 'string' ? value : typeof value === 'number' ? String(value) : ''
}

function rank(value: unknown): number | null {
  return typeof value === 'number' ? value : null
}

function change(meta: Meta, key: string): Change | undefined {
  const changes = meta.changes
  if (!changes || typeof changes !== 'object') return undefined
  const value = (changes as Record<string, unknown>)[key]
  return value && typeof value === 'object' ? (value as Change) : undefined
}

function slotKey(value: unknown): 'chat' | 'fast' | 'embedding' {
  return value === 'fast' || value === 'embedding' ? value : 'chat'
}

/** Who did it: their name, "a deleted account", or Syna itself for system events. */
export function actorName(event: AuditEvent, t: TFunction<'audit'>): string {
  if (!event.actor) return t('actor.system')
  return event.actor.name ?? event.actor.email ?? t('actor.deleted')
}

export function auditWriter(event: AuditEvent): Writer | null {
  if (event.action !== 'mcp.write') {
    // What a token's write did along the way (a version, the memory of a page), and what
    // Syna did meanwhile, go inside the burst of writes they belong to.
    // Of Syna's own events, only the memory of a page follows what an agent wrote.
    if (!event.actor) return { joins: true, target: mirrorOf(event) }
    return event.actor.token_id
      ? { joins: true, tokenId: event.actor.token_id, userId: event.actor.user_id }
      : null
  }
  return {
    tokenId:
      event.actor?.token_id ??
      (typeof event.metadata.token_id === 'string' ? event.metadata.token_id : null),
    userId: event.actor?.user_id,
    name: typeof event.metadata.client_name === 'string' ? event.metadata.client_name : null,
    label: event.actor?.token_name,
    target: event.target_type,
  }
}

const mirrorOf = (event: AuditEvent) =>
  event.target_type === 'memory_item' &&
  event.metadata.kind === 'page' &&
  event.metadata.source_type === 'page'
    ? 'page'
    : null

export function auditWriteSummary(events: AuditEvent[]) {
  const target = events[0]?.target_type
  if (events.some((event) => event.outcome === 'failure')) return 'attempts'
  if (events.some((event) => event.target_type !== target)) return 'changes'
  switch (target) {
    case 'page':
      return events.every((event) => event.target_id) &&
        new Set(events.map((event) => event.target_id)).size === events.length
        ? 'pages'
        : 'page'
    case 'database':
    case 'database_row':
    case 'database_view':
    case 'whiteboard':
    case 'conversation':
    case 'memory_item':
    case 'project':
    case 'workspace':
      return target
    default:
      return 'changes'
  }
}

export function describeAgentWrite(
  event: AuditEvent,
  t: TFunction<'audit'>,
  target?: string | null,
  personal = false,
): string {
  const tool = text(event.metadata.tool)
  const client = text(event.metadata.client_name) || t('mcp.unknownClient')
  const operation = Object.hasOwn(labels.mcp.tools, tool)
    ? t(`mcp.tools.${tool as keyof typeof labels.mcp.tools}`)
    : t('mcp.otherTool')
  return t(personal ? 'mcp.writePersonal' : 'mcp.write', {
    operation: target ? t('mcp.withTarget', { operation, target }) : operation,
    client,
    actor: actorName(event, t),
  })
}

/**
 * One event of the audit log as a sentence in the current language, such as
 * "Ada Lovelace changed the role of bob@example.com from Editor to Admin".
 * Unknown actions get a generic sentence, never the raw action code alone.
 */
export function describeEvent(
  event: AuditEvent,
  t: TFunction<'audit'>,
  tCommon: TFunction,
  context: DescribeContext,
): string {
  const meta = event.metadata as Meta
  const actor = actorName(event, t)
  const email = text(meta.email)
  const role = (value: unknown) =>
    typeof value === 'string' && ['owner', 'admin', 'editor', 'viewer'].includes(value)
      ? tCommon(`roles.${value as 'owner'}`)
      : ''
  const level = (value: unknown) => {
    const found = rank(value)
    return found === null ? t('level.none') : context.levelName(found)
  }
  const project = (id: unknown) =>
    (typeof id === 'string' && context.projectName(id)) || t('project.unknown')
  const targetProject = project(event.target_id)
  const conversation = event.target_id ? context.conversationName(event.target_id) : ''
  const failed = event.outcome === 'failure'
  // Some events of a project carry only its id.
  const name =
    text(meta.name) ||
    (event.target_type === 'project' && event.target_id
      ? (context.projectName(event.target_id) ?? '')
      : '')

  const plain = () => {
    const key = plainKey(event, name)
    return key
      ? t(`plain.${key}`, {
          actor,
          name,
          email: email || text(meta.to),
          conversation,
          from: level(meta.from),
          to: level(meta.to),
        })
      : undefined
  }
  // The names of a project the reader cannot open any more are left out by the server.
  if (event.target_type === 'project' && Object.keys(meta).length === 0) {
    const said = plain()
    if (said) return said
  }

  switch (event.action) {
    case 'session.end':
      return meta.reason === 'refresh_token_reused'
        ? t('events.appKeyReused', { actor })
        : (plain() ?? actor)
    case 'auth.sign_in': {
      if (meta.method === 'passkey') {
        if (!failed) return t('events.signInPasskey', { actor })
        return email
          ? t('events.signInPasskeyFailedAs', { email })
          : t('events.signInPasskeyFailed')
      }
      if (text(meta.app)) return t('events.signInApp', { actor, device: text(meta.app) })
      if (!failed) return t('events.signIn', { actor })
      const reason = text(meta.reason)
      return reason === 'deactivated'
        ? t('events.signInDeactivated', { email })
        : t('events.signInFailed', { email })
    }
    case 'auth.sign_out':
      return t('events.signOut', { actor })
    case 'instance.setup':
      return failed ? t('events.setupFailed') : t('events.setup', { actor })
    case 'instance.change_settings': {
      const changes = (meta.changes ?? {}) as Meta
      if (changes.workspace_creation === 'everyone') return t('events.creationEveryone', { actor })
      if (changes.workspace_creation === 'instance_admins')
        return t('events.creationAdmins', { actor })
      return t('events.instanceSettings', { actor })
    }
    case 'user.create':
      return t('events.userCreate', { actor, email })
    case 'user.reset_password':
      return t('events.resetPassword', { email })
    case 'user.grant_instance_admin':
      return event.actor
        ? t('events.grantAdmin', { actor, email })
        : t('events.grantAdminCli', { email })
    case 'user.revoke_instance_admin':
      return t('events.revokeAdmin', { actor, email })
    case 'user.deactivate':
      return t('events.deactivate', { actor, email })
    case 'user.reactivate':
      return t('events.reactivate', { actor, email })
    case 'user.set_avatar':
      return t('events.setAvatar', { actor })
    // Also when an account is deactivated, by whoever deactivated it.
    case 'user.remove_avatar':
      return t('events.removeAvatar', { actor })
    case 'passkey.add':
      return failed
        ? t('events.passkeyAddFailed', { actor })
        : t('events.passkeyAdd', { actor, name: text(meta.name) })
    case 'passkey.rename':
      return t('events.passkeyRename', { actor, from: text(meta.from), to: text(meta.to) })
    case 'passkey.remove':
      return t('events.passkeyRemove', { actor, name: text(meta.name) })
    case 'google_account.connect':
      return t('events.googleConnect', { actor })
    case 'google_account.disconnect': {
      const deactivated = meta.reason === 'deactivated'
      const said = deactivated
        ? t('events.googleDisconnectDeactivated')
        : t('events.googleDisconnect', { actor })
      return meta.revocation === 'pending' ? `${said} ${t('events.googlePending')}` : said
    }
    // A revocation tried again after Google did not confirm it at first.
    case 'google_account.revoke':
      if (failed) {
        // Overdue: still tried, after a long time. Abandoned: the stored token is unreadable.
        return meta.revocation === 'overdue'
          ? t('events.googleRevokeOverdue')
          : t('events.googleRevokeAbandoned')
      }
      return meta.revocation === 'shared'
        ? t('events.googleRevokeShared')
        : t('events.googleRevoked')
    // Only from the command line, for a lost or stolen device.
    case 'user.remove_passkeys':
      return t('events.removePasskeys', { email })
    case 'job.retry':
      return t('events.jobRetry', { actor })
    case 'workspace.create':
      return t('events.workspaceCreate', { actor, name: text(meta.name) })
    case 'workspace.change_page_display':
      return t('events.workspacePageDisplay', { actor })
    case 'workspace.update': {
      const name = change(meta, 'name')
      if (name)
        return t('events.workspaceRename', { actor, from: text(name.from), to: text(name.to) })
      return t('events.workspaceAddress', { actor })
    }
    case 'workspace.trash':
      return t('events.workspaceTrash', { actor })
    case 'workspace.restore':
    case 'server_workspace.restore':
      return t('events.workspaceRestore', { actor })
    case 'workspace.purge':
    case 'server_workspace.purge':
      return t('events.workspacePurge')
    case 'project.moved_imported_items':
      return t('events.movedImports', { actor })
    case 'project.trash':
      return t('events.projectTrash', { actor })
    case 'project.restore':
      return t('events.projectRestore', { actor })
    case 'project.purge':
      return t('events.projectPurge')
    case 'workspace.change_settings': {
      const ceiling = change(meta, 'external_processing_max_rank')
      if (ceiling) {
        return ceiling.to === null || ceiling.to === undefined
          ? t('events.ceilingRemoved', { actor })
          : t('events.ceilingSet', { actor, level: level(ceiling.to) })
      }
      return t('events.workspaceSettings', { actor })
    }
    case 'workspace.change_models': {
      const slot = t(`slot.${slotKey(meta.slot)}`)
      const to = meta.to as { model?: unknown } | null
      return to
        ? t('events.modelSet', { actor, slot, model: text(to.model) })
        : t('events.modelReset', { actor, slot })
    }
    case 'level.create':
      return t('events.levelCreate', { actor, name: text(meta.name) })
    case 'level.update': {
      const name = change(meta, 'name')
      if (name) return t('events.levelRename', { actor, from: text(name.from), to: text(name.to) })
      return t('events.levelRecolor', { actor, name: level(meta.rank) })
    }
    case 'member.change_role':
      return t('events.memberRole', { actor, email, from: role(meta.from), to: role(meta.to) })
    case 'member.change_clearance':
      return t('events.memberClearance', {
        actor,
        email,
        from: level(meta.from),
        to: level(meta.to),
      })
    case 'member.change_projects':
      if (typeof meta.external === 'boolean')
        return t(meta.external ? 'events.memberExternal' : 'events.memberInternal', {
          actor,
          email,
        })
      // Which projects were added or removed is said by events of their own.
      return meta.to === 'all'
        ? t('events.memberAllProjects', { actor, email })
        : meta.from === 'some'
          ? t('events.memberProjects', { actor, email })
          : t('events.memberSomeProjects', { actor, email })
    case 'member.change_status':
      return meta.to === 'suspended'
        ? t('events.memberSuspend', { actor, email })
        : t('events.memberReactivate', { actor, email })
    case 'member.remove':
      return t('events.memberRemove', { actor, email })
    case 'invite.create':
      return t('events.inviteCreate', { actor, email, role: role(meta.role) })
    case 'invite.accept':
      return t('events.inviteAccept', { actor, role: role(meta.role) })
    case 'invite.revoke':
      return t('events.inviteRevoke', { actor, email })
    case 'project.create':
      return t('events.projectCreate', { actor, name: text(meta.name) })
    case 'project.rename':
      return t('events.projectRename', { actor, from: text(meta.from), to: text(meta.to) })
    case 'project.change_visibility':
      return meta.to === 'private'
        ? t('events.projectPrivate', { actor, name: text(meta.name) })
        : t('events.projectOpen', { actor, name: text(meta.name) })
    case 'project.change_page_display':
      return t('events.projectPageDisplay', { actor })
    case 'project.change_agent_guide':
      return t('events.projectAgentGuide', { actor, name: text(meta.name) })
    case 'project.change_default_level':
      return t('events.projectLevel', {
        actor,
        name: text(meta.name),
        from: level(meta.from),
        to: level(meta.to),
      })
    case 'project.change_fact_review_mode':
      return meta.to === 'queue'
        ? t('events.projectQueue', { actor, name: text(meta.name) })
        : t('events.projectAuto', { actor, name: text(meta.name) })
    case 'project_member.add':
      return meta.role
        ? t('events.projectMemberAddAs', {
            actor,
            email,
            project: targetProject,
            role: role(meta.role),
          })
        : t('events.projectMemberAdd', { actor, email, project: targetProject })
    case 'project_member.change_role':
      return meta.to
        ? t('events.projectMemberRole', {
            actor,
            email,
            project: targetProject,
            role: role(meta.to),
          })
        : t('events.projectMemberRoleReset', { actor, email, project: targetProject })
    case 'project_member.remove':
      return t('events.projectMemberRemove', { actor, email, project: targetProject })
    case 'conversation.create':
      return t('events.conversationCreate', { actor, name: conversation })
    case 'conversation.update':
      return t('events.conversationUpdate', { actor, name: conversation })
    case 'conversation.archive':
      return event.actor
        ? t('events.conversationArchive', { actor, name: conversation })
        : t('events.conversationArchiveAuto', { name: conversation })
    case 'conversation.unarchive':
      return t('events.conversationUnarchive', { actor, name: conversation })
    case 'conversation.start_call':
      return t('events.conversationCall', { actor, name: conversation, host: text(meta.host) })
    case 'conversation.change_level':
      return t('events.conversationLevel', {
        actor,
        name: conversation,
        from: level(meta.from),
        to: level(meta.to),
      })
    case 'conversation.change_visibility':
      return meta.to === 'private'
        ? t('events.conversationPrivate', { actor, name: conversation })
        : t('events.conversationPublic', { actor, name: conversation })
    case 'conversation.change_memory':
      return meta.exclude_from_memory
        ? t('events.conversationOutOfMemory', { actor, name: conversation })
        : t('events.conversationInMemory', { actor, name: conversation })
    case 'linked_server.link':
      return t('events.linkedServerLink', { actor, server: text(meta.server) })
    case 'linked_server.unlink':
      return meta.reason
        ? t('events.linkedServerStop', { actor: email || actor, server: text(meta.server) })
        : t('events.linkedServerUnlink', { actor, server: text(meta.server) })
    case 'linked_server.end':
      return t('events.linkedServerEnd', { actor, server: text(meta.server) })
    case 'token.create':
      if (meta.linked) return t('events.linkAccept', { actor, name: text(meta.name) })
      return t('events.tokenCreate', { actor, name: text(meta.name) })
    case 'token.revoke':
      return t('events.tokenRevoke', { actor, name: text(meta.name) })
    case 'mcp.write':
      return describeAgentWrite(event, t)
    case 'agent.write':
      return describeAgentWrite(event, t, null, true)
    case 'mcp.feedback':
      return t('mcp.feedback', { client: text(meta.client_name) || t('mcp.unknownClient') })
    case 'attachment.create':
      return t('events.attachmentCreate', { actor, project: project(meta.project_id) })
    case 'attachment.trash':
      return t('events.attachmentTrash', { actor, project: project(meta.project_id) })
    case 'page.create':
      return t('events.pageCreate', { actor, project: project(meta.project_id) })
    case 'page.rename':
      return t('events.pageRename', { actor })
    case 'page.lock':
      return t('events.pageLock', { actor })
    case 'page.unlock':
      return t('events.pageUnlock', { actor })
    case 'database.change_row_access':
      return t(event.metadata.private ? 'events.rowsLimited' : 'events.rowsOpened', { actor })
    case 'page.change_display':
      return t('events.pageDisplay', { actor })
    case 'page.change_cover':
      return t('events.pageCover', { actor })
    case 'page.move':
      return t('events.pageMove', { actor })
    case 'page.change_level':
      return t('events.pageLevel', { actor, from: level(meta.from), to: level(meta.to) })
    case 'page.trash':
      return t('events.pageTrash', { actor })
    case 'page.restore':
      return t('events.pageRestore', { actor })
    case 'page.purge':
      return event.actor ? t('events.pagePurge', { actor }) : t('events.pagePurgeAuto')
    case 'page_revision.create':
      return meta.restored_from_id
        ? t('events.revisionRestore', { actor })
        : t('events.revisionSave', { actor })
    default:
      return plain() ?? t('events.unknown', { actor })
  }
}

type PlainKey = keyof typeof labels.plain

/**
 * The sentence of an action that needs nothing but a few names: `plain` in the strings is
 * the table, by action. A more precise one is used when there is one: `_failed`, `_auto`
 * (nobody did it), `_self` (joined or left), `_private`, `_named`.
 */
function plainKey(event: AuditEvent, name: string): PlainKey | undefined {
  const meta = event.metadata as Meta
  const key = event.action.replace('.', '_')
  const variants = [
    event.outcome === 'failure' && '_failed',
    !event.actor && '_auto',
    (meta.via === 'join' || meta.via === 'leave') && '_self',
    meta.private === true && '_private',
    name && '_named',
    '',
  ]
  return variants
    .filter((variant) => typeof variant === 'string')
    .map((variant) => `${key}${variant}`)
    .find((found): found is PlainKey => Object.hasOwn(labels.plain, found))
}

/** The actions the filter offers, in the order they are listed. */
export const WORKSPACE_ACTIONS = [
  'member.change_role',
  'member.change_clearance',
  'member.change_projects',
  'member.change_status',
  'member.change_end',
  'member.end_stay',
  'member.remove',
  'invite.create',
  'invite.accept',
  'invite.revoke',
  'project.create',
  'project.rename',
  'project.moved_imported_items',
  'project.trash',
  'project.restore',
  'project.purge',
  'project.change_visibility',
  'project.change_default_level',
  'project.change_page_display',
  'project.change_agent_guide',
  'project.change_fact_review_mode',
  'project_member.add',
  'project_member.change_role',
  'project_member.change_end',
  'project_member.remove',
  'level.create',
  'level.update',
  'workspace.update',
  'workspace.trash',
  'workspace.restore',
  'workspace.change_settings',
  'workspace.change_page_display',
  'workspace.change_models',
  'token.create',
  'token.revoke',
  'mcp.write',
  'agent.write',
  'agent.run',
  'conversation.create',
  'conversation.change_level',
  'conversation.change_visibility',
  'conversation.archive',
  'database.change_row_access',
  'database.change_people',
  'page.change_level',
  'page.share_with_person',
  'page.change_person_access',
  'page.stop_sharing_with_person',
  'page.lock',
  'page.unlock',
  'page.change_display',
  'page.trash',
  'page.purge',
] as const

export const INSTANCE_ACTIONS = [
  'auth.sign_in',
  'auth.sign_out',
  'user.create',
  'user.deactivate',
  'user.reactivate',
  'user.grant_instance_admin',
  'user.revoke_instance_admin',
  'user.reset_password',
  'instance.setup',
  'instance.change_settings',
  'token.create',
  'token.revoke',
  'linked_server.link',
  'linked_server.unlink',
  'linked_server.end',
  'mcp.feedback',
  'job.retry',
  'server_workspace.restore',
  'server_workspace.purge',
] as const

export type FilterAction = (typeof WORKSPACE_ACTIONS)[number] | (typeof INSTANCE_ACTIONS)[number]

type WorkspaceArea = 'people' | 'projects' | 'settings' | 'assistant' | 'agents'
type InstanceArea = 'signIns' | 'accounts' | 'server' | 'jobs'

function areaOf(action: (typeof WORKSPACE_ACTIONS)[number]): WorkspaceArea {
  if (action === 'mcp.write') return 'assistant'
  if (action.startsWith('agent.')) return 'agents'
  if (/^(member|invite|project_member|token)\./.test(action)) return 'people'
  return /^(workspace|level)\./.test(action) ? 'settings' : 'projects'
}

function instanceAreaOf(action: (typeof INSTANCE_ACTIONS)[number]): InstanceArea {
  if (action.startsWith('auth.')) return 'signIns'
  if (/^(user|token|linked_server)\./.test(action)) return 'accounts'
  return action === 'job.retry' ? 'jobs' : 'server'
}

export interface ActionFamily {
  id: WorkspaceArea | InstanceArea
  actions: FilterAction[]
}

/** The few families the filter offers in place of the long list: each action is in one. */
export const WORKSPACE_FAMILIES: ActionFamily[] = (
  ['people', 'projects', 'settings', 'assistant', 'agents'] as const
).map((id) => ({ id, actions: WORKSPACE_ACTIONS.filter((action) => areaOf(action) === id) }))

export const INSTANCE_FAMILIES: ActionFamily[] = (
  ['signIns', 'accounts', 'server', 'jobs'] as const
).map((id) => ({ id, actions: INSTANCE_ACTIONS.filter((action) => instanceAreaOf(action) === id) }))

/** The key of an action's label: dots would be read as nesting. */
export function actionKey(action: FilterAction): string {
  return action.replace('.', '_')
}
