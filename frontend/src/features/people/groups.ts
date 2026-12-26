import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { Level } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { useReachWords } from './words'

export type PeopleGroup = Schemas['GroupOut']
export type GroupChange = Schemas['GroupChange']
/** All of a group, as a save leaves it. */
export type GroupState = Omit<Schemas['GroupUpdate'], 'revision' | 'confirm'>
/** Changes not saved yet, with the group they were made on: saved as changes of that one, they
 * are refused when somebody else saved it meanwhile. */
export interface GroupDraft {
  base: GroupState
  revision: string
  state: GroupState
}
type Effect = GroupChange['effects'][number]

export const groupsKey = (workspaceId: string) => ['workspaces', workspaceId, 'groups'] as const

/** All the groups for who manages the workspace; for others those they are responsible for. */
export function useGroups(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: groupsKey(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/groups', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
  })
}

/** Reads again what a group changes: who is here, what they open, whom a mention reaches. */
export function useRefreshGroups(workspaceId: string) {
  const queryClient = useQueryClient()
  return useCallback(
    () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workspaces', workspaceId] }),
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: ['messaging', 'mention-groups', workspaceId] }),
      ]),
    [queryClient, workspaceId],
  )
}

/** The changes of a draft on the group as it is now. What somebody else saved meanwhile stays:
 * of a person, a project or a field they changed too, theirs counts. Who or what either of them
 * took away is out. */
export function onto(
  { base, state }: Pick<GroupDraft, 'base' | 'state'>,
  now: GroupState,
): GroupState {
  const mine = <T>(was: T, wanted: T, is: T) =>
    JSON.stringify(was) === JSON.stringify(is) ? wanted : is
  const list = <T>(of: (state: GroupState) => T[], id: (one: T) => string) => {
    const find = (from: GroupState, key: string) => of(from).find((one) => id(one) === key)
    const keys = new Set([...of(now), ...of(state)].map(id))
    return [...keys].flatMap((key) => {
      const was = find(base, key)
      const wanted = find(state, key)
      return was && !wanted ? [] : (mine(was, wanted, find(now, key)) ?? [])
    })
  }
  return {
    name: mine(base.name, state.name, now.name),
    role: mine(base.role, state.role, now.role),
    clearance_rank: mine(base.clearance_rank, state.clearance_rank, now.clearance_rank),
    people_duty_adds: mine(base.people_duty_adds, state.people_duty_adds, now.people_duty_adds),
    people: list(
      (from) => from.people,
      (one) => one.user_id,
    ),
    projects: list(
      (from) => from.projects ?? [],
      (one) => one.project_id,
    ),
  }
}

/** Who a sentence names one by one; more people than these are a number. */
const NAMED = 3

/** What a change does, in sentences: "Sara and Luca will no longer open Prices." */
export function useChangeWords(nameOf: (userId: string) => string | undefined, levels: Level[]) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const { join, naming } = useReachWords()

  return (change: GroupChange): { gains: boolean; text: string }[] => {
    // The same thing about the same people is said once, with the projects together.
    const told = new Map<string, Effect[]>()
    for (const effect of change.effects) {
      const { gains, what, role, clearance_rank, action, user_ids } = effect
      const key = JSON.stringify([gains, what, role, clearance_rank, action, [...user_ids].sort()])
      told.set(key, [...(told.get(key) ?? []), effect])
    }
    return [...told.values()].map((effects) => {
      const { gains, what, role, clearance_rank, action, user_ids } = effects[0]!
      const count = user_ids.length
      const names = user_ids.map(nameOf)
      const who =
        count <= NAMED && names.every(Boolean)
          ? join(names as string[])
          : t('wsPeople.people.total', { count })
      const level = levels.find((item) => item.rank === clearance_rank)
      const text = t(`wsPeople.groups.effect.${what}.${gains ? 'more' : 'less'}`, {
        who,
        count,
        projects: naming(
          // A project who is looking does not open has no name for them.
          effects.map((effect) => ({
            name: effect.project_name ?? t('wsPeople.groups.hiddenProject'),
          })),
          6,
        ),
        able: role ? t(`wsPeople.able.${role as 'admin' | 'editor' | 'viewer'}`) : '',
        level: level ? levelName(level, tCommon) : '',
        action: action ? t(`wsAllowed.what.${action}`) : '',
      })
      return { gains, text }
    })
  }
}
