import { Check, Eye, Pencil, Settings } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Level } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { Avatar } from '@/components/ui/Avatar'
import { SearchField } from '@/components/ui/Input'
import type { ReachProject } from '@/features/people/reach'
import { ProjectMark } from '@/features/people/ReachFields'
import { useReachWords } from '@/features/people/words'
import { matches, searchWords } from '../../lines/registry'
import { isIn, personReach } from './data'
import type { Person } from './data'

/** With more people than this, a field finds them. */
const FILTERED = 12
const JOBS = { admin: Settings, editor: Pencil, viewer: Eye }
const ROLES = ['admin', 'editor', 'viewer'] as const

/** What somebody does in a project, when it is not what they do in the workspace. */
function jobIn(person: Person, projectId: string) {
  const { role } = person.member
  if (role === 'owner' || role === 'admin') return null
  const own = person.access?.projects.find((grant) => grant.project_id === projectId)?.own_role
  return ROLES.find((one) => one === own && own !== role) ?? null
}

/** Everybody and every project in one table. */
export function Grid({
  people,
  projects,
  levels,
}: {
  people: Person[]
  projects: ReachProject[]
  levels: Level[]
}) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const { reach } = useReachWords()
  const [query, setQuery] = useState('')
  const words = searchWords(query)
  const rows = words.length
    ? people.filter(({ member }) => matches(words, `${member.name} ${member.email}`))
    : people
  const used = ROLES.filter((role) =>
    people.some((person) => projects.some((project) => jobIn(person, project.id) === role)),
  )
  const tag = 'shrink-0 rounded-xs bg-muted px-1.5 py-0.5 text-xs font-semibold text-fg-muted'
  return (
    <div className="grid gap-2">
      {people.length > FILTERED ? (
        <SearchField
          value={query}
          onValueChange={setQuery}
          label={t('wsPeople.people.search')}
          placeholder={t('wsPeople.people.search')}
          className="max-w-80"
        />
      ) : null}
      <div
        // Focusable, so the keyboard can scroll it.
        tabIndex={0}
        role="region"
        aria-label={t('lines.ws.grid')}
        className="relative max-h-[70dvh] overflow-auto rounded-sm outline-none focus-visible:shadow-focus"
      >
        <table className="w-full border-separate border-spacing-0 text-sm">
          <thead>
            <tr className="[&>th]:sticky [&>th]:top-0 [&>th]:z-10 [&>th]:border-b [&>th]:border-border [&>th]:bg-raised [&>th]:py-2">
              <th scope="col" className="left-0 z-20! text-left">
                <span className="sr-only">{t('wsPeople.grid.person')}</span>
              </th>
              <th scope="col" className="px-2 text-left font-semibold whitespace-nowrap">
                {t('wsPeople.grid.upTo')}
              </th>
              {projects.map((project) => (
                <th key={project.id} scope="col" title={project.name} className="px-1.5">
                  <span className="grid place-items-center">
                    <ProjectMark project={project} />
                  </span>
                  <span className="sr-only">{project.name}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((person) => {
              const { member } = person
              const level = [...levels].reverse().find((one) => one.rank <= member.clearance_rank)
              const manages = member.role === 'owner' || member.role === 'admin'
              const note = !member.account_active
                ? t('wsPeople.grid.blocked')
                : member.status !== 'active'
                  ? t('wsPeople.grid.suspended')
                  : !manages && !member.all_projects
                    ? reach(member.role, personReach(person, projects), projects)
                    : null
              return (
                <tr key={member.user_id} className="[&>*]:border-b [&>*]:border-border">
                  <th
                    scope="row"
                    className="sticky left-0 z-5 bg-raised py-1.5 pr-3 text-left font-regular"
                  >
                    <span className="flex items-center gap-2 whitespace-nowrap">
                      <Avatar name={member.name} userId={member.user_id} size="sm" decorative />
                      {member.name}
                      {note ? <span className={tag}>{note}</span> : null}
                    </span>
                  </th>
                  <td className="px-2 whitespace-nowrap text-fg-muted">
                    {!isIn(member)
                      ? null
                      : member.role === 'owner'
                        ? t('wsPeople.grid.everything')
                        : level
                          ? levelName(level, tCommon)
                          : null}
                  </td>
                  {projects.map((project) => {
                    const opens = person.access?.projects.some(
                      (grant) => grant.project_id === project.id,
                    )
                    const job = opens ? jobIn(person, project.id) : null
                    const Icon = job ? JOBS[job] : Check
                    const says = t(
                      job
                        ? `wsPeople.grid.job.${job}`
                        : opens
                          ? 'wsPeople.grid.opens'
                          : 'wsPeople.grid.closed',
                    )
                    return (
                      <td key={project.id} className="px-1.5 text-center">
                        {opens ? (
                          <span
                            title={says}
                            className="inline-grid size-5.5 place-items-center rounded-xs bg-secondary-soft text-secondary-text"
                          >
                            <Icon aria-hidden className="size-3.5" />
                          </span>
                        ) : null}
                        <span className="sr-only">{says}</span>
                      </td>
                    )
                  })}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {rows.length ? null : (
        <p role="status" className="text-fg-muted">
          {t('wsPeople.people.none')}
        </p>
      )}
      <p aria-hidden className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-fg-muted">
        {projects.map((project) => (
          <span key={project.id} className="inline-flex items-center gap-1.5">
            <ProjectMark project={project} />
            {project.name}
          </span>
        ))}
      </p>
      {used.length ? (
        <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-fg-muted">
          {used.map((role) => {
            const Icon = JOBS[role]
            return (
              <span key={role} className="inline-flex items-center gap-1.5">
                <Icon aria-hidden className="size-3.5" />
                {t(`wsPeople.grid.legend.${role}`)}
              </span>
            )
          })}
          <span>{t('wsPeople.grid.instead')}</span>
        </p>
      ) : null}
    </div>
  )
}
