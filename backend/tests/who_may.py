"""Who may use each route and tool: read by ``test_who_may``.

A new route goes in the line it belongs to. ``reach`` means that nothing here governs it:
what the person reads and writes decides, or it is of their own account, or public.
"""

# Of each duty and of each switch of the settings, or of who administers.
ROUTES: dict[str, str] = {
    "people": """
PATCH /workspaces/{workspace_id}/members/{user_id}
GET /workspaces/{workspace_id}/access
GET,POST /workspaces/{workspace_id}/groups
POST /workspaces/{workspace_id}/groups/{group_id}/preview
PUT /workspaces/{workspace_id}/groups/{group_id}
GET,POST /workspaces/{workspace_id}/invites
POST /workspaces/{workspace_id}/invites/bulk
POST /workspaces/{workspace_id}/invites/preview
DELETE /workspaces/{workspace_id}/invites/{invite_id}
GET /workspaces/{workspace_id}/invites/{invite_id}/assignments
POST /workspaces/{workspace_id}/invites/{invite_id}/regenerate
""",
    "ai": """
GET /workspaces/{workspace_id}/models
DELETE,PUT /workspaces/{workspace_id}/models/{slot}
POST /workspaces/{workspace_id}/models/{slot}/test
GET /workspaces/{workspace_id}/usage
""",
    "security": """
GET /workspaces/{workspace_id}/audit
GET /workspaces/{workspace_id}/public-links
DELETE /workspaces/{workspace_id}/public-links/{link_id}
GET,PATCH /workspaces/{workspace_id}/settings
""",
    "ai create_agents": """
GET /workspaces/{workspace_id}/agents
GET /agents/{agent_id}
PUT /agents/{agent_id}/enabled
PUT /agents/{agent_id}/budget
GET /agents/{agent_id}/runs
GET /agent-runs/{run_id}
POST /agent-runs/{run_id}/stop
""",
    "create_projects": """
POST /workspaces/{workspace_id}/projects
""",
    "public_links": """
GET /databases/{database_id}/forms/{view_id}/public-preview
POST /databases/{database_id}/forms/{view_id}/public-link
POST /pages/{page_id}/public-link/preview
PATCH,POST /pages/{page_id}/public-link
POST /projects/{project_id}/site/preview
PUT /projects/{project_id}/site
""",
    "export": """
GET /databases/{database_id}/export
POST /workspaces/{workspace_id}/exports
""",
    "guests": """
PUT /pages/{page_id}/grants/{user_id}
PUT /conversations/{conversation_id}/members/{user_id}
POST /workspaces/{workspace_id}/guests
""",
    "personal_sources": """
POST /workspaces/{workspace_id}/connections
PATCH /connections/{connection_id}
POST /connections/{connection_id}/activate
POST /connections/{connection_id}/resume
""",
    "connect_apps": """
POST /auth/tokens
POST /mcp/claude-code/install/{grant}/approve
POST /oauth/requests/{request_id}/approve
""",
    "create_agents": """
GET /workspaces/{workspace_id}/agent-templates
POST /workspaces/{workspace_id}/agents
DELETE,PUT /agents/{agent_id}
POST /agents/{agent_id}/runs
""",
    "admin": """
GET,POST /workspaces/{workspace_id}/automation-webhooks
DELETE,PATCH /automation-webhooks/{webhook_id}
POST /automation-webhooks/{webhook_id}/secret
POST /automation-webhooks/{webhook_id}/resume
POST /automation-webhooks/{webhook_id}/test
GET /automation-webhooks/{webhook_id}/deliveries
GET /workspaces/{workspace_id}/connections/overview
GET /workspaces/{workspace_id}/routing-rules
GET /workspaces/{workspace_id}/unrouted-items
GET /workspaces/{workspace_id}/page-grants
GET,POST /workspaces/{workspace_id}/guests/{user_id}/conversion
POST /workspaces/{workspace_id}/mention-groups
DELETE,PUT /workspaces/{workspace_id}/mention-groups/{group_id}
POST /workspaces/{workspace_id}/bots
PATCH /bots/{bot_id}
POST /bots/{bot_id}/deactivate
POST /bots/{bot_id}/reactivate
GET,POST /bots/{bot_id}/tokens
POST /bots/{bot_id}/tokens/{token_id}/rotate
DELETE /bots/{bot_id}/tokens/{token_id}
DELETE,GET,PUT /bots/{bot_id}/events
POST /bots/{bot_id}/events/secret
POST /bots/{bot_id}/events/resume
POST /bots/{bot_id}/events/test
GET /bots/{bot_id}/deliveries
GET,PUT /workspaces/{workspace_id}/retention
GET,POST /workspaces/{workspace_id}/access-reviews
PUT /workspaces/{workspace_id}/access-reviews/schedule
GET /workspaces/{workspace_id}/access-reviews/{review_id}/file
POST /workspaces/{workspace_id}/retention/preview
DELETE /workspaces/{workspace_id}/sample
GET /workspaces/{workspace_id}/search/status
POST /workspaces/{workspace_id}/search/reindex
GET,POST /workspaces/{workspace_id}/atlassian-imports
GET /workspaces/{workspace_id}/atlassian-imports/start
POST /workspaces/{workspace_id}/atlassian-imports/from-server
GET,PATCH /atlassian-imports/{import_id}
GET /atlassian-imports/{import_id}/people
GET /atlassian-imports/{import_id}/places/{place_id}/readers
GET /atlassian-imports/{import_id}/report
GET /atlassian-imports/{import_id}/report/totals
GET /atlassian-imports/{import_id}/changed-here
GET,POST /atlassian-imports/{import_id}/parity
POST /atlassian-imports/{import_id}/confirm
POST /atlassian-imports/{import_id}/read-again
POST /atlassian-imports/{import_id}/cancel
POST /atlassian-imports/{import_id}/remove
GET,POST /workspaces/{workspace_id}/slack-imports
GET,PATCH /slack-imports/{import_id}
POST /slack-imports/{import_id}/confirm
POST /slack-imports/{import_id}/cancel
POST /slack-imports/{import_id}/remove
GET /workspaces/{workspace_id}/project-templates/saved
PATCH /workspaces/{workspace_id}
POST /workspaces/{workspace_id}/settings/preview
DELETE /workspaces/{workspace_id}/members/{user_id}
DELETE /workspaces/{workspace_id}/groups/{group_id}
POST /workspaces/{workspace_id}/levels
PATCH /workspaces/{workspace_id}/levels/{level_id}
""",
    "instance": """
GET /instance/audit
GET,PATCH /instance/settings
PUT /instance/agent-guide
GET /instance/agent-guide/projects
GET /instance/users
PATCH /instance/users/{user_id}
POST /instance/users/{user_id}/two-step/reset
GET,POST /instance/identity-providers
DELETE,PATCH /instance/identity-providers/{provider_id}
POST /instance/models/{slot}/test
GET /instance/usage
GET /instance/mcp-feedback
PATCH /instance/mcp-feedback/{feedback_id}
POST /notifications/email/test
GET /instance/status
POST /instance/status/jobs/{job_id}/retry
GET /instance/workspaces/trash
POST /instance/workspaces/trash/{workspace_id}/restore
""",
    "project_admin": """
PUT /projects/{project_id}/home
GET /projects/{project_id}/project-templates
PATCH /projects/{project_id}
PUT /projects/{project_id}/agent-guide
POST /projects/{project_id}/make-default
POST /projects/{project_id}/members
DELETE,PATCH /projects/{project_id}/members/{user_id}
""",
    "reach": """
GET /health
POST /agent-runs/{run_id}/changes/{index}/undo
POST /ask
POST /ask/stream
GET /workspaces/{workspace_id}/ask/availability
GET /ask/conversations
GET /ask/verified-answer
DELETE,GET,PATCH /ask/conversations/{conversation_id}
PUT /ask/conversations/{conversation_id}/turns/{turn_id}/feedback
GET,PUT /ask/preferences
GET,PUT /workspaces/{workspace_id}/who-knows/me
GET /workspaces/{workspace_id}/invited-people
POST /ask/intro
GET /ask/conversations/{conversation_id}/proposals
POST /ask/conversations/{conversation_id}/proposals/{proposal_id}/apply
POST /ask/conversations/{conversation_id}/proposals/{proposal_id}/undo
POST /ask/conversations/{conversation_id}/proposals/{proposal_id}/discard
POST /ask/conversations/{conversation_id}/turns/{turn_id}/actions
GET /workspaces/{workspace_id}/ask/unanswered
PATCH /workspaces/{workspace_id}/ask/unanswered/{entry_id}
GET /projects/{project_id}/ask/suggestions
GET /mcp/activity
GET /reports/options
POST /reports
GET /reports/{report_id}
POST /reports/{report_id}/close
GET /me/blocks
DELETE,PUT /me/blocks/{user_id}
POST /access-requests
GET /access-requests/{request_id}
POST /access-requests/{request_id}/answer
GET /workspaces/{workspace_id}/access-reviews/mine
POST /workspaces/{workspace_id}/access-reviews/entries/{entry_id}
GET /auth/status
POST /auth/setup
POST /auth/login
POST /auth/login/two-step
GET /auth/oidc/{provider_id}/start
GET /auth/oidc/callback
POST /auth/logout
GET,PATCH /auth/me
GET,POST /auth/me/deletion
POST /auth/me/password
DELETE,GET /auth/sessions
DELETE /auth/sessions/{session_id}
GET /auth/two-step
POST /auth/two-step/setup
POST /auth/two-step/enable
POST /auth/two-step/disable
POST /auth/two-step/recovery-codes
POST /auth/two-step/confirm
GET /auth/invites/{token}
POST /auth/invites/{token}/accept
GET /auth/tokens
DELETE /auth/tokens/{token_id}
GET /auth/passkeys
POST /auth/passkeys/registration/begin
POST /auth/passkeys/registration/finish
PATCH /auth/passkeys/{passkey_id}
POST /auth/passkeys/{passkey_id}/remove
POST /auth/login/passkey/begin
POST /auth/login/passkey/finish
POST /auth/app/codes
POST /auth/app/token
POST /auth/app/refresh
POST /auth/app/sign-out
POST /auth/app/socket-tickets
GET,POST /workspaces/{workspace_id}/automation-rules
POST /workspaces/{workspace_id}/automation-rules/dry-run
POST /workspaces/{workspace_id}/automation-rules/matches
GET /workspaces/{workspace_id}/automation-overview
DELETE,GET,PATCH /automation-rules/{rule_id}
POST /automation-rules/{rule_id}/restore-default
POST /automation-rules/{rule_id}/take-ownership
POST /automation-rules/{rule_id}/remove-agent-limits
POST /automation-rules/{rule_id}/resume
POST /automation-rules/{rule_id}/run
DELETE,PUT /automation-rules/{rule_id}/waiting-items
POST /automation-rules/{rule_id}/dry-run
GET /automation-rules/{rule_id}/matches
GET /automation-rules/{rule_id}/runs
GET,POST /pages/{page_id}/living-blocks
POST /pages/{page_id}/living-blocks/{rule_id}/detach
GET /databases/{database_id}/automation-rules
POST /database-rows/{row_id}/buttons/{property_id}/click
GET /database-rows/{row_id}/automation-history
POST /database-rows/{row_id}/automation-history/{change_id}/{decision}
DELETE,PUT /auth/me/avatar
GET /users/{user_id}/avatar
POST /capture
POST /capture/files
GET /capture/inbox
GET /capture/bookmarklet
GET,POST /capture/tokens
DELETE /capture/tokens/{token_id}
GET,POST /capture/address
GET,POST /connections/{connection_id}/capture-address
POST /capture/mail/inbound
POST /capture/mail/resend
DELETE,GET,PATCH /capture/{capture_id}
GET /capture/{capture_id}/files/{file_id}
POST /capture/{capture_id}/fetch
POST /capture/{capture_id}/file
GET /mcp/claude-code/bindings
DELETE /mcp/claude-code/bindings/{binding_id}
GET /mcp/claude-code/channels
POST /mcp/claude-code/install
GET /mcp/claude-code/install/{grant}
GET /mcp/claude-code/install/{grant}/bootstrap
POST /mcp/claude-code/install/{grant}/exchange
POST /mcp/claude-code/install/confirm
POST /mcp/claude-code/install/finalize
GET /mcp/claude-code/skill
GET /mcp/claude-code/hooks/context
POST /mcp/claude-code/hooks/finish
POST /mcp/claude-code/hooks/tasks
GET /mcp/claude-code/hooks/skills
GET /mcp/claude-code/hooks/skills/{skill_id}/files
POST /mcp/claude-code/hooks/skills/usage
GET,POST /comment-threads
GET /comment-threads/counts
GET /comment-threads/mine
POST /comment-threads/{thread_id}/anchor
POST /comment-threads/{thread_id}/read
GET /comment-threads/{thread_id}
GET,POST /comment-threads/{thread_id}/comments
POST /comment-threads/{thread_id}/resolve
POST /comment-threads/{thread_id}/reopen
GET /pages/{page_id}/suggestion-source
POST /pages/{page_id}/suggestions
POST /comment-threads/{thread_id}/suggestion/accept
POST /comment-threads/{thread_id}/suggestion/reject
DELETE,PATCH /comments/{comment_id}
DELETE,PUT /comments/{comment_id}/reactions/{emoji}
GET /connectors
GET /workspaces/{workspace_id}/connections
GET,POST /instance/connections
DELETE,GET /connections/{connection_id}
POST /connections/{connection_id}/make-instance
POST /connections/{connection_id}/memory/items/move
POST /connections/{connection_id}/check
POST /connections/{connection_id}/discover
POST /connections/{connection_id}/estimate
GET /connections/{connection_id}/audience
POST /connections/{connection_id}/sync
POST /connections/{connection_id}/pause
POST /connections/{connection_id}/retry
GET /connections/{connection_id}/runs
GET /connections/{connection_id}/deliveries
GET /connections/{connection_id}/actions
POST /connections/{connection_id}/actions/{action}
GET /connections/{connection_id}/unrestricted
POST /connections/{connection_id}/unrestricted/{item_id}/accept
POST /connections/{connection_id}/unrestricted/{item_id}/keep
GET,POST /connections/{connection_id}/routing-rules
POST /connections/{connection_id}/routing-rules/preview
GET /connections/{connection_id}/routing-rules/suggestions
GET /connections/{connection_id}/routing-rules/{rule_id}/audience
PUT /connections/{connection_id}/routing-rules/order
DELETE,PATCH /connections/{connection_id}/routing-rules/{rule_id}
POST /connections/{connection_id}/routing-rules/{rule_id}/accept
GET /connections/{connection_id}/routed-items
GET /connections/{connection_id}/reroute
GET /connections/{connection_id}/unrouted-items
GET /me/inbox/routing
GET /me/inbox/routing/counts
GET /unrouted-items/{unrouted_id}
POST /unrouted-items/{unrouted_id}/file
POST /hooks/{hook_id}
GET /memory/contradictions
GET /memory/contradictions/count
GET /memory/contradictions/{contradiction_id}
POST /memory/contradictions/{contradiction_id}/resolve
POST /memory/contradictions/{contradiction_id}/reopen
GET,PUT /databases/{database_id}/forms/{view_id}
PATCH /databases/{database_id}/forms/{view_id}/accepting
DELETE /databases/{database_id}/forms/{view_id}/public-link
GET /database-forms/{view_id}
POST /database-forms/{view_id}/submissions
GET /public/forms/{token}
POST /public/forms/{token}/submissions
DELETE,GET,POST /me/calendar
POST /me/calendar/regenerate
GET /public/calendar/{secret}.ics
GET /me/tasks/counts
GET /me/tasks
GET /me/tasks/feed
POST /projects/{project_id}/databases
GET /projects/{project_id}/databases/map
GET /projects/{project_id}/syncable-sources
POST /projects/{project_id}/databases/synced
DELETE /databases/{database_id}/source
GET /workspaces/{workspace_id}/database-presets
POST /projects/{project_id}/databases/from-preset
GET /workspaces/{workspace_id}/databases
GET,PATCH /databases/{database_id}
POST /databases/{database_id}/properties
DELETE,PATCH /databases/{database_id}/properties/{property_id}
POST /databases/{database_id}/properties/{property_id}/move
GET /databases/{database_id}/places
POST /databases/{database_id}/properties/{property_id}/fill
POST /database-rows/{row_id}/fill/{property_id}
POST /databases/{database_id}/properties/{property_id}/convert
POST /databases/{database_id}/properties/{property_id}/undo-conversion
POST /databases/{database_id}/properties/{property_id}/restore
POST /databases/{database_id}/formula/check
GET,POST /databases/{database_id}/views
POST /database-views/{view_id}/duplicate
DELETE,GET,PATCH /database-views/{view_id}
POST /database-views/{view_id}/move
POST /databases/{database_id}/views/{view_id}/restore
GET,POST /databases/{database_id}/query
POST /databases/{database_id}/queries
GET,POST /databases/{database_id}/calculations
POST /databases/{database_id}/rows
DELETE,GET,PATCH /database-rows/{row_id}
POST /database-rows/{row_id}/move
GET,POST /database-rows/{row_id}/carry-over
POST /database-rows/{row_id}/duplicate
POST /database-rows/{row_id}/restore
POST /database-rows/{row_id}/purge
GET /database-rows/{row_id}/text
GET /database-rows/{row_id}/changes
POST /databases/{database_id}/rows/spreadsheet
POST /databases/{database_id}/rows/moves
POST /databases/{database_id}/rows/bulk-update
POST /databases/{database_id}/rows/merge
POST /databases/{database_id}/rows/bulk-trash
POST /databases/{database_id}/rows/bulk-restore
GET /databases/{database_id}/linkable-pages
GET,POST /databases/{database_id}/templates
POST /database-rows/{row_id}/template
DELETE,PATCH /database-templates/{template_id}
POST /databases/{database_id}/import
GET /workspaces/{workspace_id}/exports
GET /exports/{export_id}
GET /exports/{export_id}/download
GET,POST /workspaces/{workspace_id}/favourites
DELETE /workspaces/{workspace_id}/favourites/{kind}/{target_id}
POST /workspaces/{workspace_id}/favourites/restore
PUT /workspaces/{workspace_id}/favourites/order
GET,POST /projects/{project_id}/files
GET /projects/{project_id}/files/batches
GET /projects/{project_id}/files/summary
POST /projects/{project_id}/files/trash
POST /projects/{project_id}/files/restore
GET /projects/{project_id}/files/{file_id}
PUT /projects/{project_id}/files/{file_id}/level
POST /projects/{project_id}/files/{file_id}/insert
GET /memory/items/{item_id}/file
POST /memory/items/{item_id}/file/extraction
DELETE,GET /google/account
POST /google/connect
GET /google/callback
GET /pages/{page_id}/access
GET /pages/{page_id}/grant-candidates
DELETE /pages/{page_id}/grants/{user_id}
GET /shared-pages
GET /shared-pages/{grant_id}
GET /shared-pages/{grant_id}/pages/{page_id}
GET /shared-pages/{grant_id}/pages/{page_id}/views/{view_id}
GET /shared-pages/{grant_id}/pages/{page_id}/attachments/{attachment_id}
GET,POST /shared-pages/{grant_id}/pages/{page_id}/discussions
POST /shared-pages/{grant_id}/pages/{page_id}/discussions/{thread_id}/replies
GET /workspaces/{workspace_id}/graph
GET /workspaces/{workspace_id}/graph/nodes/{node_id}
GET /workspaces/{workspace_id}/health/stale-pages
GET /projects/{project_id}/health/stale-pages
GET,POST /pages/{page_id}/review
GET,POST /me/home/briefing/summary
GET /me/home
GET /projects/{project_id}/html-pages
GET,PUT /html-pages/{page_id}/source
GET /html-pages/{page_id}/document
GET,POST /projects/{project_id}/imports
GET,PATCH /imports/{import_id}
POST /imports/{import_id}/confirm
POST /imports/{import_id}/cancel
POST /imports/{import_id}/undo
POST /me/inbox/facts/{fact_id}/review
POST /me/inbox/publications/{publication_id}/approve
POST /me/inbox/publications/{publication_id}/reject
GET /me/inbox/counts
GET /me/inbox
GET /instance
GET /instance/agent-guide
GET /instance/agent-guide/base
POST /instance/agent-guide/preview
GET /linked/hello
GET /linked/me
GET,POST /linked-servers
GET /linked-servers/callback
DELETE,PATCH /linked-servers/{server_id}
POST /linked-servers/{server_id}/check
GET /linked-servers/{server_id}/workspaces
GET /linked-servers/{server_id}/workspaces/{workspace_id}
GET /linked-servers/{server_id}/projects/{project_id}/pages
GET /linked-servers/{server_id}/pages/{page_id}/children
GET /linked-servers/{server_id}/pages/{page_id}
GET /linked-servers/{server_id}/files/{attachment_id}
GET /linked-servers/{server_id}/databases/{database_id}
GET /linked-servers/{server_id}/databases/{database_id}/rows
GET,PATCH /linked-servers/{server_id}/rows/{row_id}
GET /linked-servers/{server_id}/search
GET /linked-servers/{server_id}/notifications
GET /linked-servers/{server_id}/notifications/count
POST /linked-servers/{server_id}/notifications/read
GET /mcp/client-config
PUT /mcp/uploads/{link}
GET,POST /memory/items/{item_id}/action-items
GET /memory/items/{item_id}/prep
GET,POST /memory/items
POST /projects/{project_id}/memory/items/move
DELETE,GET,PATCH /memory/items/{item_id}
GET /memory/items/{item_id}/level-change
PUT /memory/items/{item_id}/level
PUT /memory/items/{item_id}/verified
GET /memory/items/{item_id}/summary
PUT /memory/items/{item_id}/summary/sources
POST /memory/items/{item_id}/redo
POST /memory/items/{item_id}/confirm
POST /memory/items/{item_id}/restore
GET /memory/trash
GET /memory/review
GET /memory/review/count
POST /memory/items/{item_id}/review
POST /memory/review/decisions
POST /memory/items/{item_id}/reports
POST /memory/reports/{report_id}/resolve
POST /ingest
POST /ingest/batch
GET,POST /me/memory
DELETE,PATCH /me/memory/{item_id}
POST /projects/{project_id}/channels
GET,POST /rows/{row_id}/conversation
GET /workspaces/{workspace_id}/conversations
GET /workspaces/{workspace_id}/channels
POST /workspaces/{workspace_id}/direct-conversations
GET,PATCH /conversations/{conversation_id}
GET /conversations/{conversation_id}/audience-preview
POST /conversations/{conversation_id}/archive
POST /conversations/{conversation_id}/unarchive
POST /conversations/{conversation_id}/join
POST /conversations/{conversation_id}/leave
GET /conversations/{conversation_id}/members
DELETE /conversations/{conversation_id}/members/{user_id}
POST /conversations/{conversation_id}/can-read
PATCH /conversations/{conversation_id}/preferences
GET /global-messages/conversations
POST /global-messages/direct
PUT /global-messages/read
GET /global-messages/people/{person_id}/workspaces-in-common
GET /global-messages/conversations/{conversation_id}
GET,POST /global-messages/conversations/{conversation_id}/messages
POST /global-messages/conversations/{conversation_id}/scheduled-messages
GET /global-messages/conversations/{conversation_id}/search
GET /global-messages/conversations/{conversation_id}/message-at
POST /global-messages/conversations/{conversation_id}/catch-up
GET /global-messages/conversations/{conversation_id}/pins
PUT /global-messages/conversations/{conversation_id}/read
PATCH /global-messages/conversations/{conversation_id}/preferences
PUT /messages/{message_id}/reminder
GET /conversations/{conversation_id}/language
POST /conversations/{conversation_id}/rewrite
POST /messages/{message_id}/translation
GET,POST /conversations/{conversation_id}/messages
GET /conversations/{conversation_id}/pins
GET /conversations/{conversation_id}/files
POST /conversations/{conversation_id}/attachments
GET /conversations/{conversation_id}/attachments/{attachment_id}/content
DELETE,GET,PATCH /messages/{message_id}
POST /messages/{message_id}/forward
POST /messages/{message_id}/rows
GET /messages/{message_id}/revisions
GET /messages/{message_id}/thread
DELETE,PUT /messages/{message_id}/reactions/{emoji}
POST /conversations/{conversation_id}/polls
PUT /messages/{message_id}/vote
POST /messages/{message_id}/button
POST /messages/{message_id}/close-poll
DELETE,PUT /messages/{message_id}/pin
DELETE,PUT /messages/{message_id}/saved
DELETE,PUT /messages/{message_id}/follow
GET /workspaces/{workspace_id}/threads
GET /workspaces/{workspace_id}/saved-messages
POST /conversations/{conversation_id}/read
POST /conversations/{conversation_id}/unread
GET /messaging/notifications
PATCH /messaging/notifications/{notification_id}
POST /messaging/notifications/read
GET,PUT /me/drafts
GET /workspaces/{workspace_id}/presence
DELETE,GET,PUT /auth/me/status
PUT /auth/me/away
POST /conversations/{conversation_id}/typing
GET /workspaces/{workspace_id}/messages/search
GET /workspaces/{workspace_id}/contacts
GET,POST /conversations/{conversation_id}/scheduled-messages
GET /workspaces/{workspace_id}/scheduled-messages
DELETE,GET,PATCH /scheduled-messages/{scheduled_id}
POST /scheduled-messages/{scheduled_id}/send
GET,POST /workspaces/{workspace_id}/emoji
GET /workspaces/{workspace_id}/emoji/{emoji_id}/image
DELETE /workspaces/{workspace_id}/emoji/{emoji_id}
GET,POST /workspaces/{workspace_id}/gifs
GET /workspaces/{workspace_id}/gifs/{gif_id}/image
DELETE /workspaces/{workspace_id}/gifs/{gif_id}
GET /workspaces/{workspace_id}/mention-groups
GET /bots/me
GET /bots/me/conversations
GET /bots/me/users/{user_id}
GET /workspaces/{workspace_id}/bots
GET /bots/{bot_id}
GET /bots/{bot_id}/conversations
GET /conversations/{conversation_id}/bots
DELETE,PUT /conversations/{conversation_id}/bots/{bot_id}
GET,PUT /bots/me/commands
GET /bots/{bot_id}/commands
GET,POST /conversations/{conversation_id}/commands
POST /commands/responses
GET,POST /conversations/{conversation_id}/webhooks
DELETE,PATCH /webhooks/{webhook_id}
POST /webhooks/{webhook_id}/secret
GET /webhooks/{webhook_id}/deliveries
POST /hooks/channels/{hook_id}
GET /messages/{message_id}/references
POST /message-references
DELETE /messages/{message_id}/previews
POST /conversations/{conversation_id}/calls
DELETE,GET,PUT /auth/me/meeting-link
GET /notifications
GET /notifications/counts
POST /notifications/read
GET,PATCH /notifications/settings
POST /notifications/email/unsubscribe
GET,POST /notifications/push/subscriptions
DELETE /notifications/push/subscriptions/{subscription_id}
POST /notifications/push/subscriptions/{subscription_id}/test
PATCH /notifications/{notification_id}
GET /oauth/requests/{request_id}
POST /oauth/requests/{request_id}/deny
GET /workspaces/{workspace_id}/page-display-overrides
GET,POST /projects/{project_id}/pages
GET /projects/{project_id}/private-pages
GET,PUT /pages/{page_id}/privacy
DELETE,GET,PATCH /pages/{page_id}
GET /pages/{page_id}/eligible-owners
PUT /pages/{page_id}/owner
POST /pages/{page_id}/verification
GET /pages/{page_id}/summary
PUT /pages/{page_id}/summary/sources
POST /pages/{page_id}/summary/redo
POST /pages/{page_id}/summary/confirm
POST /pages/{page_id}/link-preview
GET /pages/{page_id}/children
GET,POST /pages/{page_id}/visits
PUT /pages/{page_id}/lock
POST /pages/{page_id}/cover
PUT /pages/{page_id}/level
POST /pages/{page_id}/move
POST /pages/{page_id}/duplicate
GET /projects/{project_id}/home
POST /pages/{page_id}/restore
POST /pages/{page_id}/purge
GET /projects/{project_id}/trash
GET,PUT /pages/{page_id}/content
GET,POST /pages/{page_id}/writing
POST /pages/{page_id}/question
POST /pages/{page_id}/writing/check
GET,POST /pages/{page_id}/revisions
GET /pages/{page_id}/revisions/{revision_id}
GET /pages/{page_id}/revision-comparison
POST /pages/{page_id}/revisions/{revision_id}/restore-block
POST /pages/{page_id}/revisions/{revision_id}/restore
GET /pages/{page_id}/references
GET /pages/{page_id}/backlinks
GET /memory/items/{item_id}/backlinks
GET /references/lookup
GET,PUT /conversations/{conversation_id}/retention
POST /conversations/{conversation_id}/retention/preview
GET,POST /sample-workspace
GET /search
GET /search/suggest
GET /workspaces/{workspace_id}/search
DELETE,GET /pages/{page_id}/public-link
GET /public/shares/{token}
GET /public/shares/{token}/pages/{page_id}
GET /public/shares/{token}/pages/{page_id}/views/{view_id}
GET /public/shares/{token}/attachments/{attachment_id}
DELETE,GET,PUT /workspaces/{workspace_id}/sidebar
DELETE,GET,PUT /me/sidebar
GET /me/sidebar/contents
DELETE,GET /projects/{project_id}/site
GET /public/sites/{slug}
GET /public/sites/{slug}/items/{item_id}
GET /public/sites/{slug}/html-pages/{item_id}/document
GET /public/sites/{slug}/search
GET /public/sites/{slug}/attachments/{attachment_id}
POST /public/sites/{slug}/visits
GET /public/sites/check/s/{path}
GET,POST /projects/{project_id}/skills
POST /projects/{project_id}/skills/import
GET /projects/{project_id}/skill-trash
GET,PATCH /skills/{skill_id}
POST /skills/{skill_id}/import
GET /skills/{skill_id}/draft-revisions
GET /skills/{skill_id}/draft-revisions/{revision}
POST /skills/{skill_id}/propose
POST /skills/{skill_id}/rollback
POST /skills/{skill_id}/suspend
POST /skills/{skill_id}/trash
POST /skills/{skill_id}/restore
POST /skills/{skill_id}/purge
POST /skills/{skill_id}/duplicate
GET /skills/{skill_id}/versions
GET /skills/{skill_id}/diff
GET /skill-versions/{version_id}
GET /skill-versions/{version_id}/download
GET /skill-versions/{version_id}/review
PUT /skill-versions/{version_id}/seen
POST /skill-versions/{version_id}/comments
DELETE /skill-comments/{comment_id}
POST /skill-versions/{version_id}/approve
POST /skill-versions/{version_id}/request-changes
POST /skill-versions/{version_id}/withdraw
GET,POST /skills/{skill_id}/usage
GET /skills/{skill_id}/activity
GET,POST /workspaces/{workspace_id}/snippets
DELETE,PUT /workspaces/{workspace_id}/snippets/{snippet_id}
GET,POST /projects/{project_id}/attachments
DELETE,GET /attachments/{attachment_id}
GET /attachments/{attachment_id}/content
POST /attachments/{attachment_id}/restore
POST /pages/{page_id}/synced-blocks
GET /workspaces/{workspace_id}/synced-blocks
GET,PUT /synced-blocks/{block_id}
GET /synced-blocks/{block_id}/revisions
POST /synced-blocks/{block_id}/revisions/{revision_id}/restore
GET,POST /synced-blocks/{block_id}/detach
GET /workspaces/{workspace_id}/page-templates
GET /workspaces/{workspace_id}/project-templates
POST /projects/{project_id}/project-templates
DELETE,PATCH /project-templates/{template_id}
POST /project-templates/{template_id}/refresh
POST /project-templates/{template_id}/restore
POST /pages/{page_id}/templates
POST /projects/{project_id}/pages/from-template
DELETE,PATCH /page-templates/{template_id}
GET,POST /projects/{project_id}/whiteboards
DELETE,GET,PATCH /whiteboards/{whiteboard_id}
PUT /whiteboards/{whiteboard_id}/level
POST /whiteboards/{whiteboard_id}/move
GET /whiteboards/{whiteboard_id}/backlinks
GET /whiteboards/{whiteboard_id}/cards
POST /whiteboards/{whiteboard_id}/restore
POST /whiteboards/{whiteboard_id}/purge
GET /projects/{project_id}/whiteboard-trash
GET,PUT /whiteboards/{whiteboard_id}/scene
POST /whiteboards/{whiteboard_id}/images
POST /whiteboards/{whiteboard_id}/images/{attachment_id}/copy
GET,PUT /whiteboards/{whiteboard_id}/preview
GET,POST /workspaces
GET /workspaces/{workspace_id}
GET /workspaces/{workspace_id}/rules
GET /workspaces/{workspace_id}/members
GET /workspaces/{workspace_id}/deleted-people
GET /workspaces/{workspace_id}/levels
GET /me/projects
GET /workspaces/{workspace_id}/projects
GET /projects/{project_id}
GET /projects/{project_id}/merge-into/preview
POST /projects/{project_id}/merge-into
GET /projects/{project_id}/activity
GET /projects/{project_id}/activity/{kind}
GET /projects/{project_id}/agent-guide
GET /projects/{project_id}/members
GET /trash
GET /trash/{kind}/{target_id}/summary
POST /trash/{kind}/{target_id}
POST /trash/{kind}/{target_id}/restore
""",
}

# The tools of an assistant, an application and an agent; none has a duty, which is of a browser.
TOOLS: dict[str, str] = {
    "create_projects": "create_project",
    "admin": "delete_mention_group save_mention_group set_workspace_icon",
    "project_admin": "rename_project save_project_template set_project_home set_project_icon",
    "reach": """
add_fact add_favourite add_property add_whiteboard_diagram add_whiteboard_elements approve_fact
archive_channel ask calculate_database cancel_scheduled_message close_poll close_sprint
create_automation create_channel create_comment_thread create_database
create_database_from_preset create_html_page create_note create_page create_page_from_template
create_poll create_row_from_message create_rows create_synced_database create_upload_link
create_view create_whiteboard decide_suggestion delete_message delete_property delete_view
delete_whiteboard_elements duplicate_page duplicate_row edit_comment edit_message fill_property
find_place find_related flag_needs_redo forward_message get_agent_guide get_agent_run
get_automation get_backlinks get_comment_thread get_database get_database_form get_html_page
get_memory_item get_message get_page get_page_revision get_row get_skill get_skill_draft
get_source get_synced_block get_whiteboard give_feedback import_csv import_skill_zip
join_channel leave_channel list_agent_runs list_agents list_automations list_calls
list_comment_threads list_conversation_files list_conversation_members list_conversations
list_database_forms list_databases list_favourites list_files list_members list_mention_groups
list_mentions list_my_pages list_my_tasks list_my_threads list_notifications list_page_revisions
list_page_templates list_page_visits list_pages list_pinned_messages list_project_templates
list_projects list_review_items list_saved_messages list_scheduled_messages list_snippets
list_sources list_trash list_whiteboards list_workspaces lock_page map_databases
mark_conversation_read mark_notifications_read merge_rows move_page move_row move_whiteboard
open_direct_conversation open_row_conversation pin_message post_message purge_page purge_rows
query_database react_to_comment react_to_message read_conversation read_thread recent_changes
reject_fact remember_about_me remove_favourite rename_whiteboard reorder_favourites
reply_to_comment_thread resolve_comment_thread restore_files restore_page restore_property
restore_rows restore_view restore_whiteboard resume_automation run_automation save_message
save_row_template save_snippet schedule_message search search_messages set_derived_from
set_file_level set_page_cover set_page_icon set_whiteboard_icon stop_synced_database
suggest_edit trash_files trash_page trash_rows trash_whiteboard update_automation update_channel
update_database update_database_form update_html_page update_page update_property update_row
update_rows update_scheduled_message update_synced_block update_view update_whiteboard_elements
upload_file vote_in_poll
""",
}

# What a step of an automation does, by its ``type``.
STEPS: dict[str, str] = {
    "create_projects": "database_action",
    "personal_sources": "connection_action",
    "reach": """
summarise extract_facts classify digest notify webhook living_block set_properties create_row
duplicate_row fill_property
""",
}

# The jobs that work for a person, whose switch is asked again when they run.
JOBS: dict[str, str] = {
    "create_agents": "agents/tasks.py:run_agent",
    "create_projects personal_sources": "automations/tasks.py:run_rule",
    "export": "exports/tasks.py:build_export",
    "personal_sources": """
connections/tasks.py:sync connections/tasks.py:apply_delivery connections/tasks.py:file_waiting
connections/tasks.py:check_owners
""",
    "reach": """
automations/tasks.py:publish_draft
automations/tasks.py:replay_imported_row
automations/webhooks.py:deliver_webhook
avatars/tasks.py:delete
capture/tasks.py:fetch_page
capture/tasks.py:purge_files
capture/tasks.py:receive_resend
connections/tasks.py:remove
contradictions/tasks.py:check_contradictions
databases/tasks.py:fill_property
databases/tasks.py:sync_source
databases/tasks.py:link_pull_requests
databases/tasks.py:link_pull_request
files/tasks.py:extract_text
files/tasks.py:read_scan
imports/tasks.py:run
linked/tasks.py:revoke_linked_grant
messaging/assistant.py:answer_mention
messaging/outgoing.py:deliver_bot_event
messaging/previews.py:fetch_link_previews
messaging/tasks.py:sync_memory
messaging/tasks.py:publish_unread
messaging/tasks.py:send_scheduled
messaging/tasks.py:deliver_reminder
messaging/voice.py:transcribe
notifications/tasks.py:send_mail
notifications/tasks.py:send_notification_email
notifications/tasks.py:send_push
pages/tasks.py:sync_memory
requests/tasks.py:ask
requests/tasks.py:close
reports/tasks.py:look_again
requests/tasks.py:look_again
retention/tasks.py:delete
reviews/tasks.py:go_on
sample/tasks.py:fill
search/tasks.py:embed_pending
search/tasks.py:index_stale
search/tasks.py:reconcile_embeddings
atlassian_import/tasks.py:analyze
atlassian_import/tasks.py:bring_in
atlassian_import/tasks.py:remove
atlassian_import/tasks.py:prove
slack_import/tasks.py:analyze
slack_import/tasks.py:bring_in
slack_import/tasks.py:remove
storage/tasks.py:purge
whiteboards/tasks.py:render_preview
whiteboards/tasks.py:mirror
workspaces/tasks.py:purge_trash
agents/tasks.py:queue_due
agents/tasks.py:sweep_runs
automations/tasks.py:tick
automations/webhooks.py:sweep_webhook_deliveries
capture/tasks.py:sweep_fetches
capture/tasks.py:poll_mailbox
connections/tasks.py:schedule
connections/tasks.py:sweep
connections/tasks.py:prune
databases/tasks.py:sweep_due_rows
databases/tasks.py:sync_sources
exports/tasks.py:expire_exports
exports/tasks.py:sweep_builds
files/tasks.py:sweep_extractions
files/tasks.py:reread_scans
google/tasks.py:retry_revocations
imports/tasks.py:sweep
jobs/tasks.py:recover_stalled
jobs/tasks.py:prune
linked/tasks.py:retry_linked_revocations
mcp/tasks.py:prune_idempotency_keys
meeting_prep/tasks.py:notify_upcoming
memory/tasks.py:purge_trash
messaging/assistant.py:sweep_assistant_requests
messaging/commands.py:purge_command_invocations
messaging/outgoing.py:sweep_bot_deliveries
messaging/previews.py:prune_link_previews
messaging/tasks.py:sweep_memory_sync
messaging/tasks.py:purge_unposted_uploads
messaging/tasks.py:prune_drafts
messaging/tasks.py:sweep_scheduled
messaging/tasks.py:sweep_reminders
messaging/voice.py:sweep_transcripts
notifications/tasks.py:sweep_emails
pages/tasks.py:sweep_memory_sync
pages/tasks.py:purge_trash
pages/tasks.py:notify_dates
pages/tasks.py:notify_verification_expiry
pages/tasks.py:reconcile
realtime/tasks.py:prune
retention/tasks.py:nightly
sample/tasks.py:sweep_stalled
search/tasks.py:reconcile_all
search/tasks.py:sweep_index
skills/tasks.py:purge_trash
atlassian_import/tasks.py:sweep
slack_import/tasks.py:sweep
storage/tasks.py:purge_trash
storage/tasks.py:classify
whiteboards/tasks.py:sweep_previews
whiteboards/tasks.py:sweep_mirrors
whiteboards/tasks.py:purge_trash
workspaces/tasks.py:sweep_trash
workspaces/tasks.py:end_access
workspaces/tasks.py:tell_ends
workspaces/tasks.py:check_access
""",
}
