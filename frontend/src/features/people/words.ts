import { useTranslation } from 'react-i18next'
import { useProjects } from '@/api/hooks'
import type { Level, Role } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { inOrder, isOpen, seenBy } from './reach'
import type { Reach, ReachProject } from './reach'

/** Who a sentence is about: somebody still to come, somebody here, or the person reading. */
export type Voice = 'will' | 'sees' | 'you'

/** The projects of the workspace in the order people choose them, archived ones marked. */
export function useReachProjects(workspaceId: string) {
  const { t } = useTranslation('settings')
  const projects = useProjects(workspaceId)
  const data = projects.data
    ? inOrder(
        projects.data.map((project) =>
          project.archived
            ? { ...project, name: t('wsPeople.projects.archived', { name: project.name }) }
            : project,
        ),
      )
    : undefined
  return { data, isError: projects.isError, error: projects.error, refetch: projects.refetch }
}

/** The sentences about what somebody opens and reads, the same wherever they appear. */
export function useReachWords() {
  const { t, i18n } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const join = (names: string[], type: 'conjunction' | 'disjunction' = 'conjunction') =>
    new Intl.ListFormat(i18n.language, { type }).format(names)

  /** "A, B, C and 5 more": past `max` names, the last places are a number. */
  const naming = (projects: { name: string }[], max = 4) => {
    const names = projects.map((project) => project.name)
    if (names.length <= max) return join(names)
    const others = t('wsPeople.projects.others', { count: names.length - max + 1 })
    return join([...names.slice(0, max - 1), others])
  }

  const levels = (list: Level[]) =>
    join(
      list.map((level) => levelName(level, tCommon)),
      'disjunction',
    )

  /** "they will read everything, except what is marked Restricted or Confidential". */
  const limit = (rank: number, all: Level[], voice: Voice) => {
    const above = all.filter((level) => level.rank > rank)
    const within = all.filter((level) => level.rank <= rank)
    if (!above.length)
      return t(`wsPeople.limit.${voice}.even`, { levels: levels(within.slice(-1)) })
    if (within.length === 1) return t(`wsPeople.limit.${voice}.only`, { levels: levels(within) })
    return t(`wsPeople.limit.${voice}.but`, { levels: levels(above) })
  }

  /**
   * How far somebody reaches, in the few words that fit beside their name. `everyProject` is
   * false when `projects` are only the ones the reader opens: others may exist.
   */
  const reach = (
    role: Role,
    value: Reach,
    projects: ReachProject[],
    everyProject = true,
    /** With what their groups open too, when it is known. */
    seen = seenBy(value, projects),
  ) => {
    if (role === 'owner' || role === 'admin') return t(`wsPeople.reach.${role}`)
    if (!value.all) {
      return seen.length
        ? t('wsPeople.reach.only', { count: seen.length })
        : t('wsPeople.reach.none')
    }
    const count = seen.filter((project) => !isOpen(project)).length
    if (count) return t('wsPeople.reach.plus', { count })
    return t(
      everyProject && projects.every(isOpen) ? 'wsPeople.reach.all' : 'wsPeople.reach.allOpen',
    )
  }

  return { join, naming, limit, reach, levels }
}
