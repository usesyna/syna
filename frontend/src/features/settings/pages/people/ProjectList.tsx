import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { isOpen } from '@/features/people/reach'
import type { Grant, ReachProject } from '@/features/people/reach'
import { ProjectMark } from '@/features/people/ReachFields'
import { useReachWords } from '@/features/people/words'
import { useUntilWords } from '@/features/people/ends'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsPaths } from '@/lib/paths'
import { useSaveLine } from '../../lines/context'
import { Thing } from '../../lines/Line'
import type { AccessGroup } from '../../api'
import { Item, Items, touch } from '../pieces'
import { isIn, useRefreshPeople } from './data'
import type { Person } from './data'

const FIRST = 8

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

const grantIn = (person: Person, projectId: string) =>
  person.access?.projects.find((grant) => grant.project_id === projectId)

/** The same people turned around: who opens each project, and who does not. */
export function ProjectList({
  people,
  projects,
  groups,
  onChoose,
}: {
  people: Person[]
  projects: ReachProject[]
  groups: AccessGroup[]
  /** Leads to the choice of projects of somebody. */
  onChoose: (userId: string) => void
}) {
  const { t } = useTranslation('settings')
  const { join } = useReachWords()
  const active = people.filter((person) => isIn(person.member))
  return (
    <div>
      {projects.map((project) => {
        const inside = active.filter((person) => grantIn(person, project.id))
        const out = active.filter((person) => !grantIn(person, project.id))
        const value = !isOpen(project)
          ? t('wsPeople.project.private', { count: inside.length })
          : !out.length
            ? t('wsPeople.project.everyone')
            : out.length > 2
              ? t('wsPeople.project.exceptMany', { count: out.length })
              : t('wsPeople.project.except', { names: join(out.map((one) => one.member.name)) })
        return (
          <Thing
            key={project.id}
            id={`project:${project.id}`}
            full
            icon={<ProjectMark project={project} />}
            name={project.name}
            value={
              <span className="flex flex-wrap items-center gap-x-2.5 gap-y-1 font-regular text-fg">
                {value}
                <span aria-hidden className="inline-flex gap-0.5">
                  {inside.slice(0, 5).map(({ member }) => (
                    <Avatar
                      key={member.user_id}
                      name={member.name}
                      userId={member.user_id}
                      size="xs"
                      decorative
                    />
                  ))}
                </span>
              </span>
            }
          >
            <ProjectPanel
              project={project}
              inside={inside}
              out={out}
              groups={groups}
              onChoose={onChoose}
            />
          </Thing>
        )
      })}
    </div>
  )
}

function ProjectPanel({
  project,
  inside,
  out,
  groups,
  onChoose,
}: {
  project: ReachProject
  inside: Person[]
  out: Person[]
  groups: AccessGroup[]
  onChoose: (userId: string) => void
}) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const refresh = useRefreshPeople()
  const { save, saving } = useSaveLine(`project:${project.id}`)

  const { join } = useReachWords()
  const until = useUntilWords()

  const add = async (userId: string, role: Grant['role'], ends_on: string | null = null) => {
    await unwrap(
      api.POST('/api/v1/projects/{project_id}/members', {
        params: { path: { project_id: project.id } },
        body: { user_id: userId, role, ends_on },
      }),
    )
    await refresh(userId, project.id)
  }
  const remove = async (userId: string) => {
    await unwrap(
      api.DELETE('/api/v1/projects/{project_id}/members/{user_id}', {
        params: { path: { project_id: project.id, user_id: userId } },
      }),
    )
    await refresh(userId, project.id)
  }

  return (
    <div className="grid gap-4 pt-1 min-[761px]:pl-8.5">
      <Group title={t('wsPeople.project.opens')} people={inside}>
        {(person) => {
          const { member } = person
          const grant = grantIn(person, project.id)
          const own = grant?.own_role ?? null
          const through = groups
            .filter((group) => grant?.group_ids?.includes(group.id))
            .map((group) => group.name)
          const role = own === 'admin' || own === 'editor' || own === 'viewer' ? own : null
          const manages = member.role === 'owner' || member.role === 'admin'
          const everywhere = !manages && isOpen(project) && member.all_projects
          // Only a group opens it to them: out of the group, out of here.
          const grouped = through.length > 0 && !grant?.added
          const last = !member.all_projects && person.access?.projects.length === 1
          const why = manages
            ? t('wsPeople.project.why.manages')
            : everywhere
              ? t('wsPeople.project.why.all')
              : through.length
                ? t('wsPeople.project.why.group', { groups: join(through) })
                : last
                  ? t('wsPeople.project.why.last')
                  : null
          const job =
            role && !manages && role !== member.role ? t(`wsPeople.project.job.${role}`) : null
          const ends = grant?.ends_on ? capital(until(grant.ends_on)) : null
          return {
            sub: [why, job, ends].filter(Boolean).join('. ') || undefined,
            end:
              manages || grouped ? null : everywhere || last ? (
                <Button
                  size="sm"
                  variant="ghost"
                  className={touch}
                  aria-label={t('wsPeople.project.chooseFor', { name: member.name })}
                  onClick={() => onChoose(member.user_id)}
                >
                  {t('wsPeople.project.choose')}
                </Button>
              ) : (
                <Button
                  size="sm"
                  className={touch}
                  disabled={saving}
                  aria-label={t('wsPeople.project.removeFor', {
                    name: member.name,
                    project: project.name,
                  })}
                  onClick={() =>
                    void save(() => remove(member.user_id), {
                      undo: () => add(member.user_id, role, grant?.ends_on),
                      keepOpen: true,
                    })
                  }
                >
                  {t('wsPeople.project.remove')}
                </Button>
              ),
          }
        }}
      </Group>
      {out.length ? (
        <Group title={t('wsPeople.project.closed', { count: out.length })} people={out}>
          {({ member }) => ({
            end: (
              <Button
                size="sm"
                className={touch}
                disabled={saving}
                aria-label={t('wsPeople.project.addFor', {
                  name: member.name,
                  project: project.name,
                })}
                onClick={() =>
                  void save(() => add(member.user_id, null), {
                    undo: () => remove(member.user_id),
                    keepOpen: true,
                  })
                }
              >
                {t('wsPeople.project.add')}
              </Button>
            ),
          })}
        </Group>
      ) : null}
      <div>
        <Button size="sm" asChild className={touch}>
          <Link to={settingsPaths.project(workspace.slug, project.slug)}>
            {t('wsPeople.project.settings')}
          </Link>
        </Button>
      </div>
    </div>
  )
}

function Group({
  title,
  people,
  children,
}: {
  title: string
  people: Person[]
  children: (person: Person) => { sub?: ReactNode; end?: ReactNode }
}) {
  const { t } = useTranslation('settings')
  const [all, setAll] = useState(false)
  const shown = all || people.length <= FIRST + 2 ? people : people.slice(0, FIRST)
  return (
    <div>
      <p className="text-sm font-semibold">{title}</p>
      <Items label={title}>
        {shown.map((person) => (
          <Item
            key={person.member.user_id}
            icon={<Avatar name={person.member.name} userId={person.member.user_id} decorative />}
            title={person.member.name}
            {...children(person)}
          />
        ))}
      </Items>
      {shown.length < people.length ? (
        <button
          type="button"
          onClick={() => setAll(true)}
          className="min-h-9 cursor-pointer rounded-xs text-sm font-semibold text-fg-muted outline-none hover:text-fg focus-visible:shadow-focus max-[760px]:min-h-11"
        >
          {t('wsPeople.people.more', { count: people.length - shown.length })}
        </button>
      ) : null}
    </div>
  )
}
