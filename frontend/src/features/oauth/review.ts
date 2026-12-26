import table from './review.json'

/**
 * What an MCP client connected with OAuth will and will never be able to do, for each
 * choice of the consent page. The table is checked against the tools of the MCP server by
 * the backend tests (test_oauth.py), so it says exactly what the grant allows.
 */
export type CanKey =
  | 'readEverywhere'
  | 'readIn'
  | 'ask'
  | 'members'
  | 'feedback'
  | 'write'
  | 'delete'
  | 'readConversations'
  | 'postConversations'
  | 'linkNotifications'
  | 'linkRows'
export type CannotKey =
  | 'beyondYou'
  | 'share'
  | 'changeAnything'
  | 'conversations'
  | 'postConversations'
  | 'otherWorkspaces'
  | 'linkPass'
  | 'linkRest'

export interface ConsentChoices {
  readOnly: boolean
  conversations: boolean
  /** The workspace by name; null for every workspace of the person. */
  workspace: string | null
}

export interface ConsentReview {
  can: { key: CanKey; params?: Record<string, string | number> }[]
  cannot: CannotKey[]
}

export function consentReview({
  readOnly,
  conversations,
  workspace,
}: ConsentChoices): ConsentReview {
  const row =
    table[
      `${readOnly ? 'readOnly' : 'readWrite'}${conversations ? 'Conversations' : ''}` as keyof typeof table
    ]
  const can = row.can.map((key) =>
    key !== 'read'
      ? { key: key as CanKey }
      : workspace === null
        ? { key: 'readEverywhere' as const }
        : { key: 'readIn' as const, params: { workspace } },
  )
  const cannot = row.cannot as CannotKey[]
  return { can, cannot: workspace === null ? cannot : [...cannot, 'otherWorkspaces'] }
}

/**
 * The same for another Syna server the person links to this one. It reaches only the routes
 * the server opens to links (`syna.linked.accepting`), never a conversation.
 */
export function linkReview({ readOnly, workspace }: ConsentChoices): ConsentReview {
  const cannot: CannotKey[] = ['beyondYou', 'linkPass', readOnly ? 'changeAnything' : 'linkRest']
  return {
    can: [
      workspace === null ? { key: 'readEverywhere' } : { key: 'readIn', params: { workspace } },
      { key: 'linkNotifications' },
      ...(readOnly ? [] : [{ key: 'linkRows' as const }]),
    ],
    cannot: [
      ...cannot,
      'conversations',
      ...(workspace === null ? [] : ['otherWorkspaces' as const]),
    ],
  }
}

/** What the conversations switch means with the access chosen next to it. */
export function conversationsNote(
  readOnly: boolean,
  conversations: boolean,
): 'conversationsOff' | 'conversationsRead' | 'conversationsWrite' {
  if (!conversations) return 'conversationsOff'
  return readOnly ? 'conversationsRead' : 'conversationsWrite'
}
