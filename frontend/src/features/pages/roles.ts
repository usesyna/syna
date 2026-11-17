import type { Role } from '@/api/hooks'

/** Editors, admins and owners change pages; viewers read them. */
export function canEdit(role: Role | undefined): boolean {
  return role === 'owner' || role === 'admin' || role === 'editor'
}

/** Whether pages can be created and changed in a project. */
export function canEditIn(project: { role: Role }): boolean {
  return canEdit(project.role)
}
