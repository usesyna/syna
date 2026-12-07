import type { Skill, SkillDraftUpdate } from './api'

/** What the editor holds of a draft: the fields and the files other than SKILL.md. */
export interface DraftState {
  name: string
  description: string
  body: string
  files: Record<string, string>
  /** Paths of the files that are images: their content is a data URI, not text. */
  images: string[]
}

export const SKILL_FILE = 'SKILL.md'
export const DESCRIPTION_LIMIT = 1024

export function draftOf(skill: Skill): DraftState {
  return {
    name: skill.name,
    description: skill.description,
    body: skill.body,
    files: Object.fromEntries(skill.files.map((file) => [file.path, file.content])),
    images: skill.files.filter((file) => file.binary).map((file) => file.path),
  }
}

/** The save that turns `saved` into `draft`, without its revision; null when nothing changed. */
export function changesBetween(
  saved: DraftState,
  draft: DraftState,
): Omit<SkillDraftUpdate, 'expected_revision'> | null {
  const update: Omit<SkillDraftUpdate, 'expected_revision'> = {}
  if (draft.name !== saved.name && draft.name.trim()) update.name = draft.name
  if (draft.description !== saved.description) update.description = draft.description
  if (draft.body !== saved.body) update.body = draft.body
  const put = Object.entries(draft.files)
    .filter(([path, content]) => saved.files[path] !== content)
    .map(([path, content]) => ({ path, content }))
  const removed = Object.keys(saved.files).filter((path) => !(path in draft.files))
  if (put.length) update.put_files = put
  if (removed.length) update.delete_paths = removed
  return Object.keys(update).length ? update : null
}

const SCRIPT_EXTENSIONS = new Set([
  'bash', 'bat', 'cjs', 'cmd', 'fish', 'go', 'js', 'lua', 'mjs', 'php', 'pl', 'ps1', 'py',
  'r', 'rb', 'sh', 'swift', 'ts', 'zsh',
]) // prettier-ignore

/**
 * Whether a file reads as code an agent can run, the way the server decides it:
 * by its extension, a shebang, or a place under `scripts/`. The server's answer
 * wins once the file is saved.
 */
export function looksLikeScript(path: string, content: string): boolean {
  const extension = path.includes('.') ? path.split('.').pop()!.toLowerCase() : ''
  return path.startsWith('scripts/') || SCRIPT_EXTENSIONS.has(extension) || content.startsWith('#!')
}

/** A path a file can be saved at: relative, without empty or dot segments. */
export function validPath(path: string): boolean {
  if (!path || path.startsWith('/') || path.includes('\\')) return false
  if (path === SKILL_FILE) return false
  return path.split('/').every((part) => part !== '' && part !== '.' && part !== '..')
}
