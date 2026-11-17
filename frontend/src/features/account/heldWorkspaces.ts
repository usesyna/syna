import type { Me } from '@/api/hooks'

type Held = Me['workspaces_requiring_two_step'][number]

/** The way the API derives a workspace address from its name. */
export function slugOf(name: string): string {
  return name
    .normalize('NFKD')
    .replace(/[^ -~]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 63)
    .replace(/-+$/, '')
}

/**
 * The workspaces behind an address that is not among the ones the person can open, when it may
 * be one that waits for two-step verification. The API names those without their address, so
 * the best match is by name, and when none matches they are all offered.
 */
export function heldBehind(slug: string, held: Held[]): Held[] {
  const exact = held.filter((workspace) => slugOf(workspace.name) === slug)
  return exact.length > 0 ? exact : held
}
