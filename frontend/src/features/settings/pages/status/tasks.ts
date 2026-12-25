/** What a job of the server is about, in words that mean something to who runs it. */
export type TaskKind =
  'imports' | 'index' | 'ai' | 'automations' | 'messages' | 'exports' | 'cleaning' | 'other'

const EXACT: Record<string, TaskKind> = {
  'capture.purge_files': 'cleaning',
  'databases.fill_property': 'ai',
  'databases.sync_source': 'imports',
  'memory.check_contradictions': 'ai',
  'messaging.sync_memory': 'index',
  'messaging.transcribe': 'ai',
  'pages.sync_memory': 'index',
  'whiteboards.mirror': 'index',
}

const GROUPS: Record<string, TaskKind> = {
  ask: 'ai',
  automations: 'automations',
  avatars: 'cleaning',
  capture: 'imports',
  connections: 'imports',
  exports: 'exports',
  files: 'imports',
  imports: 'imports',
  mail: 'messages',
  messaging: 'messages',
  notifications: 'messages',
  search: 'index',
  storage: 'cleaning',
  workspaces: 'cleaning',
}

export function taskKind(name: string): TaskKind {
  return EXACT[name] ?? GROUPS[name.split('.')[0] ?? ''] ?? 'other'
}
