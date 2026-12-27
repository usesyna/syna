import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import {
  auditWriteSummary,
  describeAgentWrite,
  describeEvent,
  INSTANCE_ACTIONS,
  INSTANCE_FAMILIES,
  WORKSPACE_ACTIONS,
  WORKSPACE_FAMILIES,
  actionKey,
} from './describe'
import type { AuditEvent, DescribeContext } from './describe'

const LEVELS: Record<number, string> = { 0: 'Public', 10: 'Internal', 20: 'Restricted' }
const context: DescribeContext = {
  levelName: (rank) => LEVELS[rank] ?? String(rank),
  projectName: (id) => (id === 'p1' ? 'Atlas' : undefined),
  conversationName: (id) => (id === 'c1' ? '#general' : "a channel you can't open"),
}

/** What the server records with no sentence of its own in the code: verbs by area. */
const PLAIN: Record<string, string> = {
  access_request: 'create approve decline close',
  access_review: 'schedule start finish',
  invite: 'regenerate',
  member: 'convert_guest change_access correct_access',
  two_step: 'enable disable start_setup regenerate_recovery_codes',
  session: 'end end_others',
  user: 'update_profile change_password set_password reset_two_step link_identity',
  identity_provider: 'create update delete',
  email: 'test',
  instance: 'backup restore',
  search: 'reindex',
  sample_workspace: 'create remove',
  capture_token: 'create revoke',
  capture_address: 'renew',
  capture: 'file',
  token: 'activate finalize',
  audience: 'create change_members delete',
  mention_group: 'create update delete',
  custom_emoji: 'create delete',
  workspace_gif: 'create delete',
  snippet: 'create update delete',
  conversation_member: 'add remove change_role',
  conversation_bot: 'add remove',
  webhook: 'create update pause resume rotate_secret revoke',
  bot: 'create update deactivate reactivate events_configure events_rotate_secret events_disable events_resume commands_update events_pause',
  agent: 'create update enable disable delete pause run undo',
  bot_token: 'create rotate revoke',
  automation_webhook: 'create update delete rotate_secret resume pause',
  database:
    'create create_from_preset update export import follow_source unfollow_source change_people',
  database_row:
    'duplicate bulk_update bulk_trash bulk_restore click_button confirm_automation dismiss_automation undo_automation automate',
  database_property: 'create update move delete restore convert undo_conversion',
  database_view: 'create update delete restore',
  database_template: 'save delete',
  database_form: 'update open close publish revoke submit mark_needs_attention',
  automation_rule:
    'create update delete move restore_default take_ownership resume remove_agent_limits detach_block pause run',
  automation_publication: 'prepare replace withdraw expire publish approve reject',
  whiteboard: 'create trash restore purge rename change_icon change_level move reorder',
  skill:
    'create trash restore purge propose revise approve request_changes withdraw suspend rollback comment duplicate download',
  page: 'duplicate review verify change_owner change_privacy share_with_person change_person_access stop_sharing_with_person reorder reset_verification insert_answer',
  page_template: 'save use update delete',
  project_template: 'save use update refresh delete restore workspace instance_wide',
  project:
    'archive unarchive change_icon change_home change_verification_policy make_default merged_into',
  attachment: 'restore raise_level purge',
  connection:
    'create activate update delete pause resume retry request_sync sync purge make_instance move_fallback retarget run_action accept_unrestricted keep_restricted file_waiting rule_create rule_update rule_accept rule_delete rule_reorder rule_pause',
  import: 'create change_target confirm cancel undo complete fail',
  site: 'publish unpublish',
  public_link: 'create update resume revoke suspend',
  export: 'request download',
  memory_item:
    'create update approve reject verify unverify raise_level lower_level change_audience trash restore purge',
  memory_file: 'retry_extraction',
  memory_report: 'create resolve',
  fact_contradiction: 'resolve reopen',
  ask: 'review_unanswered',
  comment: 'delete',
  favourite: 'reorder',
  sidebar: 'updated reset',
}

function event(action: string, metadata: Record<string, unknown> = {}, extra = {}): AuditEvent {
  return {
    id: '00000000-0000-0000-0000-000000000001',
    occurred_at: '2026-11-17T10:00:00Z',
    workspace_id: 'w1',
    action,
    outcome: 'success',
    actor: {
      user_id: 'u1',
      name: 'Ada Lovelace',
      email: 'ada@example.com',
      token_id: null,
      token_name: null,
    },
    target_type: null,
    target_id: null,
    metadata,
    ip: null,
    ...extra,
  }
}

function sentence(item: AuditEvent, language = 'en'): string {
  return describeEvent(
    item,
    i18n.getFixedT(language, 'audit'),
    i18n.getFixedT(language, 'common'),
    context,
  )
}

describe('describeEvent', () => {
  it('says whether somebody gets every project or only some', () => {
    const said = (from: string, to: string, language = 'en') =>
      sentence(event('member.change_projects', { email: 'bob@x.com', from, to }), language)
    expect(said('some', 'all')).toBe(
      'Ada Lovelace gave bob@x.com every project open to the workspace',
    )
    expect(said('all', 'some')).toBe('Ada Lovelace limited bob@x.com to some projects')
    expect(said('some', 'some')).toBe('Ada Lovelace changed the projects of bob@x.com')
    expect(said('all', 'some', 'it')).toBe('Ada Lovelace ha limitato bob@x.com ad alcuni progetti')
  })

  it('has a sentence for every action the server records', () => {
    const actions = Object.entries(PLAIN).flatMap(([area, verbs]) =>
      verbs.split(' ').map((verb) => `${area}.${verb}`),
    )
    for (const language of ['en', 'it']) {
      const generic = language === 'en' ? 'made a change' : 'ha fatto una modifica'
      for (const action of actions)
        for (const outcome of ['success', 'failure'])
          for (const extra of [{}, { actor: null }]) {
            const said = sentence(event(action, {}, { outcome, ...extra }), language)
            expect(said, action).not.toContain(generic)
            expect(said, action).not.toMatch(/[{}]/)
          }
    }
  })

  it('says a name only when the event carries it, and who did it only when somebody did', () => {
    const icon = { target_type: 'project', target_id: 'gone' }
    expect(sentence(event('project.change_icon', { name: 'Site' }, icon))).toBe(
      'Ada Lovelace changed the icon of the project Site',
    )
    expect(sentence(event('project.change_icon', {}, icon))).toBe(
      'Ada Lovelace changed the icon of a project',
    )
    expect(sentence(event('project.make_default', {}, { ...icon, target_id: 'p1' }))).toBe(
      'Ada Lovelace chose Atlas as the project that gathers what has none',
    )
    expect(sentence(event('project.create', {}, icon))).toBe('Ada Lovelace created a project')
    const channel = { target_type: 'conversation', target_id: 'c1' }
    expect(sentence(event('conversation_member.add', { via: 'join' }, channel))).toBe(
      'Ada Lovelace joined #general',
    )
    expect(sentence(event('database_form.submit', {}, { actor: null }))).toBe(
      'Someone filled in the form of a database from the web',
    )
    expect(sentence(event('invite.regenerate', { email: 'bob@x.com' }))).toBe(
      'Ada Lovelace made a new invite link for bob@x.com',
    )
    expect(sentence(event('whiteboard.change_level', { from: 0, to: 20 }))).toBe(
      'Ada Lovelace changed the level of a whiteboard from Public to Restricted',
    )
  })

  it('puts every action of the filter in one family', () => {
    const inFamilies = (families: typeof WORKSPACE_FAMILIES) =>
      families.flatMap((family) => family.actions).sort()
    expect(inFamilies(WORKSPACE_FAMILIES)).toEqual([...WORKSPACE_ACTIONS].sort())
    expect(inFamilies(INSTANCE_FAMILIES)).toEqual([...INSTANCE_ACTIONS].sort())
  })

  it('says what became of a Google account given up', () => {
    expect(sentence(event('google_account.disconnect', { revocation: 'revoked' }))).toBe(
      'Ada Lovelace disconnected their Google account',
    )
    expect(
      sentence(
        event('google_account.disconnect', { revocation: 'pending', reason: 'deactivated' }),
      ),
    ).toBe(
      'A Google account was disconnected when its person was deactivated (Google has yet to confirm the access ended: Syna keeps asking)',
    )
    expect(sentence(event('google_account.revoke', { revocation: 'revoked' }))).toBe(
      'Google confirmed the access of a disconnected Google account ended',
    )
    expect(
      sentence(event('google_account.revoke', { revocation: 'abandoned' }, { outcome: 'failure' })),
    ).toBe(
      'The access of a disconnected Google account could not be ended: Syna can no longer read it',
    )
    expect(
      sentence(event('google_account.revoke', { revocation: 'overdue' }, { outcome: 'failure' })),
    ).toBe(
      "Google hasn't confirmed for 30 days that the access of a disconnected Google account ended: Syna keeps asking",
    )
  })

  it('names roles and levels in plain words', () => {
    expect(
      sentence(event('member.change_role', { email: 'bob@x.com', from: 'editor', to: 'admin' })),
    ).toBe('Ada Lovelace changed the role of bob@x.com from Editor to Admin')
    expect(
      sentence(event('member.change_clearance', { email: 'bob@x.com', from: 10, to: 20 })),
    ).toBe('Ada Lovelace changed the clearance of bob@x.com from Internal to Restricted')
  })

  it('speaks Italian too', () => {
    expect(
      sentence(
        event('member.change_role', { email: 'bob@x.com', from: 'editor', to: 'admin' }),
        'it',
      ),
    ).toBe('Ada Lovelace ha cambiato il ruolo di bob@x.com: ora è Amministratore, prima era Editor')
    expect(
      sentence(event('member.change_status', { email: 'bob@x.com', to: 'suspended' }), 'it'),
    ).toBe('Ada Lovelace ha sospeso bob@x.com')
  })

  it('says when a profile photo changed or went', () => {
    expect(sentence(event('user.set_avatar', {}))).toBe('Ada Lovelace changed their profile photo')
    expect(sentence(event('user.remove_avatar', {}), 'it')).toBe(
      'Ada Lovelace ha tolto una foto del profilo',
    )
  })

  it('tells a sign-in with a passkey and what happened to passkeys', () => {
    expect(sentence(event('auth.sign_in', { method: 'passkey' }))).toBe(
      'Ada Lovelace signed in with a passkey',
    )
    expect(sentence({ ...event('auth.sign_in', { method: 'passkey' }), outcome: 'failure' })).toBe(
      'A sign-in with a passkey was refused',
    )
    expect(sentence(event('passkey.add', { name: 'MacBook' }))).toBe(
      'Ada Lovelace added the passkey MacBook',
    )
    expect(sentence(event('passkey.rename', { from: 'Passkey', to: 'Phone' }), 'it')).toBe(
      'Ada Lovelace ha rinominato una passkey da Passkey a Phone',
    )
    expect(sentence(event('user.remove_passkeys', { email: 'bob@x.com' }))).toBe(
      'The passkeys of bob@x.com were removed from the command line',
    )
  })

  it('tells suspension from reactivation', () => {
    expect(sentence(event('member.change_status', { email: 'b@x.com', to: 'suspended' }))).toBe(
      'Ada Lovelace suspended b@x.com',
    )
    expect(sentence(event('member.change_status', { email: 'b@x.com', to: 'active' }))).toBe(
      'Ada Lovelace reactivated b@x.com',
    )
  })

  it('finds the project of a project membership', () => {
    expect(
      sentence(event('project_member.add', { email: 'b@x.com', role: null }, { target_id: 'p1' })),
    ).toBe('Ada Lovelace added b@x.com to Atlas')
    expect(
      sentence(event('project_member.remove', { email: 'b@x.com' }, { target_id: 'gone' })),
    ).toBe('Ada Lovelace removed b@x.com from a deleted project')
  })

  it('reads the workspace settings changes', () => {
    expect(
      sentence(
        event('workspace.change_settings', {
          changes: { external_processing_max_rank: { from: null, to: 10 } },
        }),
      ),
    ).toBe('Ada Lovelace set the external processing limit to Internal')
    expect(
      sentence(
        event('workspace.change_settings', {
          changes: { external_processing_max_rank: { from: 10, to: null } },
        }),
      ),
    ).toBe('Ada Lovelace removed the external processing limit')
    expect(sentence(event('workspace.change_models', { slot: 'fast', to: null }))).toBe(
      'Ada Lovelace put the automations model back to the instance default',
    )
  })

  it('handles refused sign-ins, system events and deleted accounts', () => {
    expect(
      sentence(
        event(
          'auth.sign_in',
          { email: 'eve@x.com', reason: 'invalid_credentials' },
          { outcome: 'failure', actor: null },
        ),
      ),
    ).toBe('A sign-in as eve@x.com was refused: wrong email or password')
    expect(sentence(event('page.purge', {}, { actor: null }))).toBe(
      'A page was deleted for good after 30 days in the trash',
    )
    expect(
      sentence(
        event(
          'token.revoke',
          { name: 'CI' },
          { actor: { user_id: 'u9', name: null, email: null, token_id: null } },
        ),
      ),
    ).toBe('A deleted account revoked the access token CI')
  })

  it('never shows an unknown action code', () => {
    expect(sentence(event('something.new'))).toBe('Ada Lovelace made a change')
  })

  it('names the operation, client and readable target', () => {
    const write = event('mcp.write', { tool: 'update_page', client_name: 'Cursor' })
    expect(sentence(write)).toBe('Updated a page · Cursor for Ada Lovelace')
    expect(
      describeAgentWrite(write, i18n.getFixedT('it', 'audit'), 'Note del progetto', true),
    ).toBe('Ha aggiornato una pagina «Note del progetto» · Cursor')
    expect(sentence(event('mcp.write', { tool: 'future_tool' }))).not.toMatch(
      /mcp\.write|future_tool/,
    )
  })

  it('has a sentence and a label for every action of the filters', () => {
    const t = i18n.getFixedT('en', 'audit')
    for (const action of [...WORKSPACE_ACTIONS, ...INSTANCE_ACTIONS]) {
      expect(sentence(event(action))).not.toMatch(/made a change/)
      expect(i18n.exists(`audit:actions.${actionKey(action)}`)).toBe(true)
      expect(i18n.exists(`audit:actions.${actionKey(action)}`, { lng: 'it' })).toBe(true)
      expect(t(`actions.${actionKey(action)}` as 'actions.job_retry')).not.toContain('actions.')
    }
  })

  it('names the conversation from the screen, not from the event', () => {
    const target = { target_type: 'conversation', target_id: 'c1' }
    expect(sentence(event('conversation.create', {}, target))).toBe('Ada Lovelace created #general')
    expect(sentence(event('conversation.archive', {}, { ...target, target_id: 'gone' }))).toBe(
      "Ada Lovelace archived a channel you can't open",
    )
  })
})

it('counts repeated edits to a page and refused attempts accurately', () => {
  const page = event('mcp.write', {}, { target_type: 'page', target_id: 'p1' })
  expect(auditWriteSummary([page, { ...page, id: 'later' }])).toBe('page')
  expect(auditWriteSummary([page, { ...page, outcome: 'failure' }])).toBe('attempts')
})
