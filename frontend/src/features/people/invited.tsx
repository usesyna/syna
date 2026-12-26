import { useQuery } from '@tanstack/react-query'
import { Mail } from 'lucide-react'
import { useCallback, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { cn } from '@/lib/cn'
import { peopleKeys } from './api'

/** Someone invited who has not joined yet, as a person property names them. */
export type InvitedPerson = Schemas['InvitedPerson']

// How many the server says who they are in one request.
const ASKED = 200

/**
 * The people invited: those to choose from, only for who sees the invitations, and who the
 * ids met in the rows stand for. Others read them without their address.
 */
export function useInvitedPeople(workspace: Workspace) {
  const { t } = useTranslation('people')
  const [met, setMet] = useState<string[]>([])
  const learn = useCallback((users: { id: string; invited?: boolean }[]) => {
    setMet((current) => {
      const fresh = users.filter((user) => user.invited && !current.includes(user.id))
      return fresh.length ? [...current, ...fresh.map((user) => user.id)] : current
    })
  }, [])
  const manages = workspace.role === 'owner' || workspace.role === 'admin'
  const choices = useQuery({
    queryKey: [...peopleKeys.invites(workspace.id), 'choices'],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/invited-people', {
          params: { path: { workspace_id: workspace.id } },
          signal,
        }),
      ),
    enabled: manages && workspace.kind !== 'personal',
    staleTime: 30_000,
  }).data
  const asked = useMemo(
    () =>
      met
        .filter((id) => !choices?.some((person) => person.id === id))
        .toSorted()
        .slice(0, ASKED),
    [met, choices],
  )
  const named = useQuery({
    queryKey: [...peopleKeys.invites(workspace.id), 'named', asked],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/invited-people', {
          params: { path: { workspace_id: workspace.id }, query: { ids: asked } },
          signal,
        }),
      ),
    enabled: asked.length > 0,
    staleTime: 30_000,
    placeholderData: (previous) => previous,
  }).data
  const people = useMemo(() => {
    const found = new Map<string, InvitedPerson>(
      met.map((id) => [id, { id, state: 'invited', email: null, user_id: null }]),
    )
    for (const person of [...(choices ?? []), ...(named ?? [])]) found.set(person.id, person)
    return found
  }, [met, choices, named])
  const invited = useCallback(
    (id: string) => {
      const person = people.get(id)
      return person?.state === 'joined' ? undefined : person
    },
    [people],
  )
  const invitedName = useCallback(
    (id: string) => {
      const person = invited(id)
      return person && (person.email || t('invited.name'))
    },
    [invited, t],
  )
  return { choices: choices ?? NOBODY, learn, invited, invitedName }
}

const NOBODY: InvitedPerson[] = []

/** What is said next to an address: that they have not answered, or can no longer. */
export function InvitedState({ person, className }: { person: InvitedPerson; className?: string }) {
  const { t } = useTranslation('people')
  if (person.state !== 'pending' && person.state !== 'expired') return null
  return (
    <span
      className={cn(
        'shrink-0 text-xs font-normal',
        person.state === 'expired' ? 'text-warning-text' : 'text-fg-subtle',
        className,
      )}
    >
      {t(`invited.${person.state}`)}
    </span>
  )
}

/** In place of the avatar of who has no account yet. */
export function InvitedMark() {
  return (
    <span
      aria-hidden
      className="grid size-4.5 shrink-0 place-items-center rounded-full border border-dashed border-border-control text-fg-subtle"
    >
      <Mail className="size-2.5" />
    </span>
  )
}

/** Someone invited, in the grey of what is not there yet. */
export function InvitedTag({ person, name }: { person: InvitedPerson; name: string }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 text-fg-subtle">
      <InvitedMark />
      <span className="truncate">{name}</span>
      <InvitedState person={person} />
    </span>
  )
}
