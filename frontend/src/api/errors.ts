import type { TFunction } from 'i18next'
import i18n from '@/i18n'
import { ApiError } from './client'
import type { Schemas } from './client'

type Action = Schemas['Action']

/*
 * Every API error carries a stable `code` such as `member.last_owner`. Known
 * codes get a translated sentence that says what to do next; an unknown one
 * shows the English `detail` of the response, and without either the message
 * follows the status code.
 */
const KNOWN_CODES: Record<string, ErrorKey> = {
  'sidebar.layout_changed': 'sidebarLayoutChanged',
  'favourite.order_changed': 'favouritesOrderChanged',
  'page.preview_changed': 'pagePreviewChanged',
  'page.tree_clearance': 'pageTreeClearance',
  'page.move_clearance': 'pageMoveClearance',
  'page.move_splits_fact': 'pageMoveSplitsFact',
  'page.private_clearance': 'levelAboveClearance',
  'page.private': 'pagePrivate',
  'page.private_files': 'pagePrivateFiles',
  'page_grant.private_page': 'grantPrivatePage',
  'page_grant.unsupported_kind': 'grantUnsupportedKind',
  'page_grant.source_audience': 'grantSourceAudience',
  'page_grant.not_allowed': 'grantNotAllowed',
  'page_grant.unknown_person': 'grantUnknownPerson',
  'page_grant.guests_only': 'grantGuestsOnly',
  'page_grant.already_reads': 'grantAlreadyReads',
  'page_grant.clearance': 'grantClearance',
  'page_grant.expiry_past': 'grantExpiryPast',
  'page_grant.not_found': 'grantGone',
  'page_grant.still_shared': 'grantStillShared',
  'page.cover_unsupported': 'pageCoverUnsupported',
  'page.locked': 'pageLocked',
  'page.writing_no_model': 'writingNoModel',
  'page.writing_ceiling': 'writingCeiling',
  'suggestion.stale': 'suggestionStale',
  'gif.invalid': 'gifInvalid',
  'gif.too_many_pixels': 'gifTooWide',
  'gif.too_long': 'gifTooLong',
  'suggestion.decided': 'suggestionDecided',
  'suggestion.unchanged': 'suggestionUnchanged',
  'suggestion.not_text': 'suggestionNotText',
  'suggestion.block_not_found': 'suggestionBlockGone',
  'place.search_failed': 'placeSearchFailed',
  'place.search_off': 'placeSearchOff',
  'place.ceiling': 'writingCeiling',
  'page.writing_failed': 'writingFailed',
  'mention_group.invalid_name': 'mentionGroupInvalidName',
  'database_row.merge_confidential': 'mergeConfidential',
  'database_row.move_not_allowed': 'moveNotAllowed',
  'database_row.move_not_yours': 'moveNotYours',
  'database_row.move_incomplete': 'moveIncomplete',
  'database.property_in_rules': 'propertyInRules',
  'database_form.status_not_allowed': 'formStatusNotAllowed',
  'mention_group.name_taken': 'mentionGroupNameTaken',
  'mention_group.changed': 'mentionGroupChanged',
  'poll.not_editable': 'pollNotEditable',
  'poll.closed': 'pollClosed',
  'button.answered': 'buttonAnswered',
  'button.bot_gone': 'buttonBotGone',
  'conversation.managers_post': 'conversationManagersPost',
  'workspace.keeps_everything': 'workspaceKeeps',
  'retention.confirm': 'retentionConfirm',
  'retention.admins_only': 'retentionAdminsOnly',
  'page.private_owner': 'pagePrivateOwner',
  'page.private_author': 'pagePrivateAuthor',
  'page.private_parent': 'pagePrivateParent',
  'page.private_ineligible': 'pagePrivateIneligible',
  'page.private_tree': 'pagePrivateTree',
  'page.private_doc_only': 'pagePrivateDocOnly',
  'html_page.invalid_source': 'htmlPageInvalidSource',
  'page.private_move': 'pagePrivateMove',
  'database.synced_value': 'databaseSyncedValue',
  'database.synced_rows': 'databaseSyncedRows',
  'database.synced_move': 'databaseSyncedMove',
  'automation_rule.block_changed': 'blockChanged',
  'content.source_audience': 'contentSourceAudience',
  'public_link.source_audience': 'contentSourceAudience',
  'project_template.private_content': 'templatePrivateContent',
  'page.private_copy': 'pagePrivateCopy',
  'page.private_evidence': 'pagePrivateEvidence',
  'bot.name_taken': 'botNameTaken',
  'bot.is_agent': 'botIsAgent',
  'agent.channels_only': 'agentChannelsOnly',
  'agent.level_above': 'agentLevelAbove',
  'agent.project_not_editable': 'agentProjectNotEditable',
  'agent.project_not_reached': 'agentProjectNotReached',
  'agent.event_not_reached': 'agentEventNotReached',
  'agent.too_many': 'agentTooMany',
  'agent.model_unavailable': 'agentModelUnavailable',
  'agent.unavailable': 'agentUnavailable',
  'agent.rate_limited': 'agentRateLimited',
  'agent.off': 'agentOff',
  'agent.stopped_by_admin': 'agentStopped',
  'agent.not_found': 'agentNotFound',
  'agent_run.not_found': 'agentRunNotFound',
  'agent_run.running': 'agentRunRunning',
  'agent_change.changed_since': 'agentChangedSince',
  'request.invalid': 'invalid',
  'server.busy': 'serverBusy',
  'messaging.invalid_cursor': 'invalid',
  'conversation.read_only': 'conversationReadOnly',
  'conversation.participants_changed': 'conversationParticipantsChanged',
  'conversation.write_target_changed': 'conversationWriteTargetChanged',
  'app.sign_in_again': 'appSignInAgain',
  'app.disabled': 'appDisabled',
  'app.browser_required': 'appBrowserRequired',
  'auth.invalid_credentials': 'invalidCredentials',
  'auth.throttled': 'throttled',
  'auth.account_deactivated': 'deactivated',
  'auth.invite_only': 'inviteOnly',
  'auth.session_required': 'browserOnly',
  'auth.token_read_only': 'tokenReadOnly',
  'auth.wrong_password': 'wrongPassword',
  'setup.invalid_token': 'invalidSetupToken',
  'setup.already_done': 'alreadySetUp',
  'invite.account_exists': 'accountExists',
  'invite.not_found': 'inviteInvalid',
  'invite.email_mismatch': 'inviteWrongAccount',
  'invite.already_member': 'alreadyMember',
  'invite.no_project': 'inviteNoProject',
  'invite.unknown_project': 'inviteProjects',
  'member.unknown_project': 'inviteProjects',
  'invite.duplicate_project': 'inviteProjects',
  'member.already_member': 'inviteeAlreadyMember',
  'member.last_owner': 'lastOwner',
  'member.projects_changed': 'memberProjectsChanged',
  'access_request.not_found': 'accessRequestClosed',
  'access_request.blocked': 'accessRequestBlocked',
  'access_request.no_end': 'accessRequestNoEnd',
  'access_request.not_enough': 'accessRequestNotEnough',
  'access_request.changed': 'accessRequestChanged',
  'access_request.group_changed': 'accessRequestGroup',
  'access_request.too_many': 'accessRequestTooMany',
  'report.not_found': 'reportGone',
  'report.message_not_found': 'reportMissing',
  'report.comment_not_found': 'reportMissing',
  'report.page_not_found': 'reportMissing',
  'report.person_not_found': 'reportMissing',
  'report.nobody': 'reportNobody',
  'report.your_own': 'reportOwn',
  'report.copy_needed': 'reportCopy',
  'report.too_many': 'reportTooMany',
  'block.yourself': 'blockYourself',
  'block.unblock_first': 'blockUnblockFirst',
  'message.not_delivered': 'notDelivered',
  'deletion.last_owner': 'deletionLastOwner',
  'deletion.held': 'deletionHeld',
  'deletion.last_instance_admin': 'deletionLastAdmin',
  'access_review.open': 'accessReviewOpen',
  'access_review.gone': 'accessReviewGone',
  'access_review.not_found': 'accessReviewGone',
  'group.changed': 'groupChanged',
  'group.confirmation_required': 'groupConfirm',
  'group.people_only': 'groupPeopleOnly',
  'group.not_yourself': 'groupNotYourself',
  'group.unknown_project': 'groupUnknownProject',
  'group.external_responsible': 'groupExternalResponsible',
  'mention_group.not_a_member': 'groupNotAMember',
  'mention_group.opens_access': 'mentionGroupOpens',
  'access.not_yourself': 'accessNotYourself',
  'access.invalid_end': 'accessInvalidEnd',
  'member.owner_end': 'memberOwnerEnd',
  'member.external_limited': 'memberExternalLimited',
  'access.external_admin': 'accessExternalAdmin',
  'member.external_responsible': 'memberExternalResponsible',
  'invite.external_limited': 'inviteExternalLimited',
  'invite.unknown_group': 'inviteUnknownGroup',
  'workspace.personal': 'personalNoMembers',
  'workspace.slug_taken': 'slugTaken',
  'workspace.creation_restricted': 'workspaceCreationRestricted',
  'permission.level_above_clearance': 'levelAboveClearance',
  'permission.clearance_above_own': 'clearanceAboveOwn',
  'permission.owner_only': 'ownerOnly',
  'permission.duty_required': 'dutyRequired',
  'models.not_approved': 'modelNotApproved',
  'duty.more_than_own': 'dutyMoreThanOwn',
  'duty.people_role': 'dutyPeopleRole',
  'duty.protected_person': 'dutyProtected',
  'duty.people_only': 'dutyPeopleOnly',
  'duty.group_needs_owner': 'dutyGroupOwner',
  'duty.needs_admin': 'dutyNeedsAdmin',
  'member.external_duty': 'memberExternalDuty',
  'member.duty_role': 'memberDutyRole',
  'permission.not_allowed_here': 'forbidden',
  'permission.role_required': 'forbidden',
  'permission.instance_admin_required': 'instanceAdminRequired',
  'token.expiry_in_past': 'expiryInPast',
  'level.rank_taken': 'levelRankTaken',
  'level.name_taken': 'levelNameTaken',
  'project_member.already_member': 'alreadyProjectMember',
  'project_member.not_workspace_member': 'notWorkspaceMember',
  'project_template.part': 'projectTemplatePart',
  'project_template.too_large': 'templateTooLarge',
  'project_template.source_gone': 'templateSourceGone',
  'project_template.instance_admin': 'templateInstanceAdmin',
  'user.last_instance_admin': 'lastInstanceAdmin',
  'calendar.already_active': 'calendarAlreadyActive',
  'models.embedding_provider': 'embeddingProvider',
  'job.not_found': 'jobNotFailed',
  'job.already_queued': 'jobAlreadyQueued',
  'job.blocked': 'jobBlocked',
  'attachment.too_large': 'tooLarge',
  'request.too_large': 'tooLarge',
  'capture.too_large': 'filesTooLarge',
  'capture.attempt_reused': 'attemptReused',
  'message.attempt_reused': 'attemptReused',
  'models.endpoint_blocked': 'endpointBlocked',
  'auth.cross_site_request': 'crossSite',
  'connection.action_target_not_found': 'actionTargetNotFound',
  'connection.purge_needs_access': 'purgeNeedsAccess',
  'auth.invalid_code': 'invalidCode',
  'auth.two_step_challenge_invalid': 'challengeExpired',
  'auth.two_step_confirmation_required': 'confirmationRequired',
  'auth.recent_sign_in_required': 'recentSignInRequired',
  'workspace.two_step_required': 'workspaceTwoStep',
  'two_step.password_required': 'twoStepPasswordRequired',
  'two_step.not_enabled': 'twoStepNotEnabled',
  'settings.two_step_not_set_up': 'requireNeedsOwnTwoStep',
  'session.not_found': 'sessionGone',
  'auth.reconfirmation_required': 'reconfirmationRequired',
  'two_step.reset_own_account': 'resetOwnTwoStep',
  'two_step.reset_admin_needs_two_step': 'resetAdminNeedsTwoStep',
  'database.conversion_needs_full_access': 'conversionNeedsFullAccess',
  'page.restricted_rows_move': 'restrictedRowsMove',
  'page.move_too_large': 'moveTooLarge',
  'project.merge_too_large': 'mergeTooLarge',
  'database.rows_hold_shared': 'rowsHoldShared',
  'database.property_decides_access': 'propertyDecidesAccess',
  'database_property.ambiguous_person': 'ambiguousPerson',
  'database_property.person_choice_changed': 'personChoiceChanged',
  'page.site_offline_confirmation_required': 'siteOfflineMove',
  'database_property.mapping_person_unavailable': 'mappingPersonUnavailable',
  'database_property.mapping_too_many_values': 'mappingTooManyValues',
  'database_property.conversion_undo_conflict': 'conversionUndoConflict',
  'database_view.filter_revision_conflict': 'filterRevisionConflict',
  'database_view.locked': 'viewLocked',
  'automation_rule.database_scope': 'databaseRuleScope',
  'automation_rule.destination_audience': 'databaseRuleAudience',
  'automation_rule.event_required': 'databaseRuleEvent',
  'database_row.change_stale': 'databaseRuleStale',
  'database_row.change_published': 'databaseRulePublished',
  'automation_rule.admin_owner_required': 'adminRuleOwner',
  'public_link.answer_blocks': 'publicLinkAnswerBlocks',
  'database.conflict': 'databaseConflict',
  'fact.revision_conflict': 'factRevisionConflict',
  'status.expiry_in_past': 'expiryInPast',
  'status.rate_limited': 'statusTooOften',
  'memory_file.retry_limited': 'fileReadTooOften',
  'claude_code.https_required': 'claudeHttpsRequired',
  'claude_code.install_link_expired': 'claudeInstallUnavailable',
}

type ErrorKey =
  | 'filesTooLarge'
  | 'attemptReused'
  | 'appSignInAgain'
  | 'appDisabled'
  | 'appBrowserRequired'
  | 'accessRequestClosed'
  | 'accessRequestBlocked'
  | 'accessRequestNoEnd'
  | 'accessRequestNotEnough'
  | 'accessRequestChanged'
  | 'accessRequestGroup'
  | 'accessRequestTooMany'
  | 'reportGone'
  | 'reportMissing'
  | 'reportNobody'
  | 'reportOwn'
  | 'reportCopy'
  | 'reportTooMany'
  | 'blockYourself'
  | 'blockUnblockFirst'
  | 'notDelivered'
  | 'deletionLastOwner'
  | 'deletionHeld'
  | 'deletionLastAdmin'
  | 'accessReviewOpen'
  | 'accessReviewGone'
  | 'botNameTaken'
  | 'botIsAgent'
  | 'agentChannelsOnly'
  | 'agentLevelAbove'
  | 'agentProjectNotEditable'
  | 'agentProjectNotReached'
  | 'agentEventNotReached'
  | 'agentTooMany'
  | 'agentModelUnavailable'
  | 'agentUnavailable'
  | 'agentRateLimited'
  | 'agentOff'
  | 'agentStopped'
  | 'agentNotFound'
  | 'agentRunNotFound'
  | 'agentRunRunning'
  | 'agentChangedSince'
  | 'databaseSyncedValue'
  | 'databaseSyncedRows'
  | 'databaseSyncedMove'
  | 'suggestionStale'
  | 'gifInvalid'
  | 'gifTooWide'
  | 'gifTooLong'
  | 'suggestionDecided'
  | 'suggestionUnchanged'
  | 'suggestionNotText'
  | 'suggestionBlockGone'
  | 'placeSearchFailed'
  | 'placeSearchOff'
  | 'writingNoModel'
  | 'writingCeiling'
  | 'writingFailed'
  | 'conversationReadOnly'
  | 'conversationParticipantsChanged'
  | 'conversationWriteTargetChanged'
  | 'sidebarLayoutChanged'
  | 'favouritesOrderChanged'
  | 'pagePreviewChanged'
  | 'pageTreeClearance'
  | 'pageMoveClearance'
  | 'pageMoveSplitsFact'
  | 'pagePrivateEvidence'
  | 'blockChanged'
  | 'contentSourceAudience'
  | 'templatePrivateContent'
  | 'pagePrivateCopy'
  | 'pagePrivateMove'
  | 'pagePrivateDocOnly'
  | 'htmlPageInvalidSource'
  | 'pagePrivateTree'
  | 'pagePrivateIneligible'
  | 'pagePrivateParent'
  | 'pagePrivateAuthor'
  | 'pagePrivateOwner'
  | 'pagePrivateFiles'
  | 'grantPrivatePage'
  | 'grantUnsupportedKind'
  | 'grantSourceAudience'
  | 'grantNotAllowed'
  | 'grantUnknownPerson'
  | 'grantGuestsOnly'
  | 'grantAlreadyReads'
  | 'grantClearance'
  | 'grantExpiryPast'
  | 'grantGone'
  | 'grantStillShared'
  | 'pageCoverUnsupported'
  | 'pageLocked'
  | 'mentionGroupInvalidName'
  | 'mergeConfidential'
  | 'moveNotAllowed'
  | 'moveNotYours'
  | 'moveIncomplete'
  | 'propertyInRules'
  | 'formStatusNotAllowed'
  | 'mentionGroupNameTaken'
  | 'mentionGroupChanged'
  | 'pollNotEditable'
  | 'pollClosed'
  | 'buttonAnswered'
  | 'buttonBotGone'
  | 'conversationManagersPost'
  | 'pagePrivate'
  | 'network'
  | 'sessionEnded'
  | 'forbidden'
  | 'notFound'
  | 'conflict'
  | 'invalid'
  | 'server'
  | 'serverBusy'
  | 'unknown'
  | 'invalidCredentials'
  | 'statusTooOften'
  | 'fileReadTooOften'
  | 'claudeHttpsRequired'
  | 'claudeInstallUnavailable'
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
  | 'dutyRequired'
  | 'modelNotApproved'
  | 'dutyMoreThanOwn'
  | 'dutyPeopleRole'
  | 'dutyProtected'
  | 'dutyPeopleOnly'
  | 'dutyGroupOwner'
  | 'dutyNeedsAdmin'
  | 'memberExternalDuty'
  | 'memberDutyRole'
  | 'expiryInPast'
  | 'browserOnly'
  | 'crossSite'
  | 'lastOwner'
  | 'memberProjectsChanged'
  | 'groupChanged'
  | 'accessExternalAdmin'
  | 'groupConfirm'
  | 'groupPeopleOnly'
  | 'groupNotYourself'
  | 'groupUnknownProject'
  | 'groupExternalResponsible'
  | 'groupNotAMember'
  | 'mentionGroupOpens'
  | 'accessNotYourself'
  | 'accessInvalidEnd'
  | 'memberOwnerEnd'
  | 'memberExternalLimited'
  | 'memberExternalResponsible'
  | 'inviteExternalLimited'
  | 'inviteUnknownGroup'
  | 'levelRankTaken'
  | 'levelNameTaken'
  | 'alreadyProjectMember'
  | 'notWorkspaceMember'
  | 'projectTemplatePart'
  | 'templateTooLarge'
  | 'templateSourceGone'
  | 'templateInstanceAdmin'
  | 'lastInstanceAdmin'
  | 'calendarAlreadyActive'
  | 'embeddingProvider'
  | 'jobNotFailed'
  | 'jobAlreadyQueued'
  | 'jobBlocked'
  | 'tokenReadOnly'
  | 'wrongPassword'
  | 'inviteProjects'
  | 'inviteNoProject'
  | 'instanceAdminRequired'
  | 'tooLarge'
  | 'endpointBlocked'
  | 'actionTargetNotFound'
  | 'purgeNeedsAccess'
  | 'invalidCode'
  | 'challengeExpired'
  | 'confirmationRequired'
  | 'recentSignInRequired'
  | 'workspaceTwoStep'
  | 'twoStepPasswordRequired'
  | 'twoStepNotEnabled'
  | 'requireNeedsOwnTwoStep'
  | 'sessionGone'
  | 'reconfirmationRequired'
  | 'resetOwnTwoStep'
  | 'resetAdminNeedsTwoStep'
  | 'conversionNeedsFullAccess'
  | 'restrictedRowsMove'
  | 'moveTooLarge'
  | 'mergeTooLarge'
  | 'rowsHoldShared'
  | 'propertyDecidesAccess'
  | 'ambiguousPerson'
  | 'personChoiceChanged'
  | 'siteOfflineMove'
  | 'mappingPersonUnavailable'
  | 'mappingTooManyValues'
  | 'conversionUndoConflict'
  | 'filterRevisionConflict'
  | 'viewLocked'
  | 'databaseRuleScope'
  | 'databaseRuleAudience'
  | 'databaseRuleEvent'
  | 'databaseRuleStale'
  | 'databaseRulePublished'
  | 'adminRuleOwner'
  | 'publicLinkAnswerBlocks'
  | 'databaseConflict'
  | 'factRevisionConflict'
  | 'withDetail'
  | 'workspaceKeeps'
  | 'retentionConfirm'
  | 'retentionAdminsOnly'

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
  const known = error.code ? KNOWN_CODES[error.code] : undefined
  if (known) return known
  // Sessions, the network and the server are better said in our own words.
  const byStatus = keyForStatus(error.status)
  if (error.detail && !['network', 'sessionEnded', 'server'].includes(byStatus)) {
    return 'withDetail'
  }
  return byStatus
}

type Who = 'off' | 'admins' | 'managers' | 'editors' | 'everyone' | 'groups'

/** Who may do something in a workspace, for somebody who may not. */
export function notAllowed(action: Action, who: Who, t: TFunction<'common'> = i18n.t): string {
  return t(`notAllowed.${who}`, { what: t(`notAllowed.what.${action}`) })
}

/**
 * A plain-language sentence for an error: what happened and what to do next.
 * Uses the current language unless a translation function is given.
 */
export function errorMessage(error: unknown, t: TFunction<'common'> = i18n.t): string {
  if (error instanceof ApiError && error.code === 'permission.not_allowed_here') {
    return notAllowed(error.params.action as Action, error.params.who as Who, t)
  }
  const key = errorKey(error)
  if (key === 'throttled') {
    const seconds = error instanceof ApiError ? error.retryAfter : null
    if (seconds) {
      return t('errors.throttledFor', { count: Math.max(1, Math.ceil(seconds / 60)) })
    }
  }
  if (key === 'tooLarge' && error instanceof ApiError) {
    const limit = Number(error.params.limit_mb)
    if (Number.isFinite(limit) && limit > 0) return t('errors.tooLargeLimit', { limit })
  }
  if (key === 'filesTooLarge' && error instanceof ApiError)
    return t('errors.filesTooLarge', { limit: Number(error.params.limit_mb) })
  if ((key === 'templateTooLarge' || key === 'moveTooLarge') && error instanceof ApiError) {
    const limit = Number(error.params.limit)
    if (Number.isFinite(limit) && limit > 0) return t(`errors.${key}`, { limit })
  }
  if (key === 'mergeTooLarge' && error instanceof ApiError) {
    return t('errors.mergeTooLarge', {
      limit: Number(error.params.limit),
      title: String(error.params.title || t('errors.mergeUntitled')),
    })
  }
  if ((key === 'ambiguousPerson' || key === 'personChoiceChanged') && error instanceof ApiError) {
    return t(`errors.${key}`, { name: String(error.params.name ?? '') })
  }
  if (key.startsWith('move') && error instanceof ApiError) {
    const refused = refusedMove(key, error, t)
    if (refused) return refused
  }
  if (key === 'propertyInRules' && error instanceof ApiError) {
    return t('errors.propertyInRules', {
      property: String(error.params.property ?? ''),
      rules: listed(error.params.rules),
    })
  }
  if (key === 'withDetail' && error instanceof ApiError) {
    return t('errors.withDetail', { detail: error.detail ?? '' })
  }
  return t(`errors.${key}`)
}

function listed(names: unknown, type: 'conjunction' | 'disjunction' = 'conjunction'): string {
  return new Intl.ListFormat(i18n.language, { type }).format(
    Array.isArray(names) ? names.map(String) : [],
  )
}

/** What keeps a row where its status is, and what to do about it. */
function refusedMove(key: ErrorKey, { params }: ApiError, t: TFunction<'common'>): string | null {
  const row = String(params.row || t('errors.mergeUntitled'))
  const to = String(params.to ?? '')
  if (key === 'moveNotYours') return t('errors.moveNotYours', { row, rule: String(params.rule) })
  if (key === 'moveIncomplete') {
    const missing = (params.missing as { name: string }[] | undefined) ?? []
    return t('errors.moveIncomplete', { row, to, missing: listed(missing.map(({ name }) => name)) })
  }
  if (key !== 'moveNotAllowed') return null
  const allowed = listed(params.allowed, 'disjunction')
  if (!allowed) return t('errors.moveNowhere', { row })
  return to
    ? t('errors.moveNotAllowed', { row, to, allowed })
    : t('errors.moveNotEmpty', { row, allowed, property: String(params.property ?? '') })
}
