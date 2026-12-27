import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorKey, errorMessage } from '@/api/errors'
import { isAdminRole, queryKeys } from '@/api/hooks'
import type { Duty, Level, Role } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { useUntilWords } from '@/features/people/ends'
import { LimitChoice, LimitClash } from '@/features/people/LimitFields'
import { isOpen, sameReach, seenBy, topRank } from '@/features/people/reach'
import type { Reach, ReachProject } from '@/features/people/reach'
import { ProjectMark, ReachFields } from '@/features/people/ReachFields'
import { canManage, grantableRoles, isLastOwner } from '@/features/people/rules'
import { Segments } from '@/features/people/Segments'
import { Until } from '@/features/people/Until'
import { useReachWords } from '@/features/people/words'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { usePageState, useSaveLine } from '../../lines/context'
import { managersOf } from '../../shell/frame'
import type { AccessGroup } from '../../api'
import { Ask, Item, LongItems, Pair, touch } from '../pieces'
import {
  firstName,
  isIn,
  openedBy,
  personReach,
  reachBody,
  reachRead,
  useRefreshPeople,
  useUpdateMember,
} from './data'
import type { Draft, MemberReach, Person } from './data'

const DUTIES: Duty[] = ['people', 'ai', 'security']

interface Question {
  title: string
  body: ReactNode
  ok: string
  danger?: boolean
  run: () => Promise<unknown>
}

/** What one person can do and see, and what can be changed about it. */
export function PersonPanel({
  person,
  people,
  projects,
  groups,
  levels,
  me,
  draft,
  onDraft,
}: {
  person: Person
  people: Person[]
  projects: ReachProject[]
  groups: AccessGroup[]
  levels: Level[]
  me: string | undefined
  /** A choice of projects not saved yet: it survives closing the line. */
  draft: Draft | undefined
  onDraft: (draft: Draft | undefined) => void
}) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const { join, limit, levels: levelList } = useReachWords()
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const notify = useToast()
  const refresh = useRefreshPeople()
  const { member } = person
  const line = `person:${member.user_id}`
  const { save, saving } = useSaveLine(line)
  const { setOpen } = usePageState()
  const update = useUpdateMember(member.user_id)
  const [question, setQuestion] = useState<Question | null>(null)
  const [stuck, setStuck] = useState(false)

  const self = member.user_id === me
  const name = firstName(member.name)
  const members = people.map((item) => item.member)
  const sole = isLastOwner(member, members)
  const duties = person.access?.duties ?? []
  const may = canManage(workspace, member, duties)
  const changesRole = may && !sole
  const others = may && !self
  // What they open, until when, and whether they stay at all is of who manages the workspace.
  const touches = others && isAdminRole(workspace.role)
  const runs = member.role === 'owner' || member.role === 'admin'
  const inside = isIn(member)
  const now = personReach(person, projects)
  const seen = runs ? projects : openedBy(person, projects)
  // What was given to them by hand; `member` says what counts, with their groups.
  const given = person.access?.given_role ?? member.role
  const givenRank = person.access?.given_clearance_rank ?? member.clearance_rank
  const mineGroups = groups.filter((group) =>
    person.access?.groups?.some((place) => place.group_id === group.id),
  )
  const raising = mineGroups.filter((group) => group.role === 'editor').map((group) => group.name)
  const mine = workspace.clearance_rank
  const voice = self ? 'you' : 'sees'
  const stay = person.access?.ends_on ?? null
  const until = useUntilWords()

  /** Asked first, so the answer to a refusal is in the question itself. */
  const settle = (undo?: () => Promise<unknown>) =>
    void save(() => Promise.resolve(), { undo, keepOpen: true })

  function changeRole(role: Role) {
    const body: Schemas['MemberUpdate'] = { role }
    // An owner reads everything: who stops being one starts from the highest level there is.
    if (member.role === 'owner') body.clearance_rank = topRank(levels)
    // Who manages the workspace has every duty: becoming one takes away those that were given.
    const lost = duties.length && (role === 'owner' || role === 'admin') ? { duties } : {}
    const back = self ? undefined : () => update({ role: given, ...lost })
    const ask = roleQuestion(role)
    if (!ask) return void save(() => update(body), { undo: back, keepOpen: true })
    setQuestion({
      ...ask,
      run: async () => {
        await update(body)
        settle(back)
      },
    })
  }

  function roleQuestion(role: Role): Omit<Question, 'run'> | null {
    const values = { name, workspace: label }
    if (role === 'owner')
      return {
        title: t('wsPeople.ask.give.title', values),
        body: t('wsPeople.ask.give.body'),
        ok: t('wsPeople.ask.give.ok'),
      }
    const lower = role as 'admin' | 'editor' | 'viewer'
    if (self) {
      const others = managersOf(members, me).filter(
        (other) => member.role !== 'owner' || other.role === 'owner',
      )
      const kind = member.role === 'owner' ? 'drop' : 'stop'
      return {
        title: t(`wsPeople.ask.${kind}.title`, values),
        body: `${t(`wsPeople.ask.self.${lower}`)} ${askingBack(others.map((one) => one.name))}`,
        ok: t(`wsPeople.ask.${kind}.ok`),
        danger: true,
      }
    }
    if (member.role === 'owner')
      return {
        title: t('wsPeople.ask.take.title', values),
        body: t(`wsPeople.ask.take.${lower}`, values),
        ok: t('wsPeople.ask.take.ok'),
        danger: true,
      }
    if (role !== 'admin') return null
    const gained = projects.filter((project) => !seen.includes(project))
    return {
      title: t('wsPeople.ask.manage.title', values),
      body: gained.length
        ? t('wsPeople.ask.manage.body', { projects: naming(gained) })
        : t('wsPeople.ask.manage.every'),
      ok: t('wsPeople.ask.manage.ok'),
    }
  }

  const { naming } = useReachWords()
  const askingBack = (names: string[]) =>
    names.length ? t('wsPeople.ask.back', { names: join(names.map(firstName), 'disjunction') }) : ''

  function changeLimit(rank: number) {
    const back = givenRank
    if (!self || rank > back) {
      const undo = self ? undefined : () => update({ clearance_rank: back })
      return void save(() => update({ clearance_rank: rank }), { undo, keepOpen: true })
    }
    const level = levels.find((item) => item.rank === rank)
    setQuestion({
      title: t('wsPeople.ask.lower.title', { level: level ? levelName(level, tCommon) : '' }),
      body: t('wsPeople.ask.lower.body', {
        levels: levelList(levels.filter((item) => item.rank > rank && item.rank <= back)),
        names: join(
          managersOf(members, me).map((one) => firstName(one.name)),
          'disjunction',
        ),
      }),
      ok: t('wsPeople.ask.lower.ok'),
      danger: true,
      run: async () => {
        await update({ clearance_rank: rank })
        settle()
      },
    })
  }

  const drop = () =>
    unwrap(
      api.DELETE('/api/v1/workspaces/{workspace_id}/members/{user_id}', {
        params: { path: { workspace_id: workspace.id, user_id: member.user_id } },
      }),
    )

  const apart = (['admin', 'editor', 'viewer'] as const)
    .map((role) => ({
      role,
      in: projects.filter((project) =>
        person.access?.projects.some(
          (grant) =>
            grant.project_id === project.id &&
            grant.own_role === role &&
            grant.own_role !== member.role,
        ),
      ),
    }))
    .filter((entry) => entry.in.length > 0)

  return (
    <div className="grid gap-5 pt-1">
      <Pair title={t(self ? 'wsPeople.person.roleYou' : 'wsPeople.person.role')}>
        {changesRole ? (
          <Segments<Role>
            label={t(self ? 'wsPeople.person.roleYou' : 'wsPeople.person.role')}
            value={given}
            disabled={saving}
            onChoose={changeRole}
            options={grantableRoles(workspace.role, given, member.is_external).map((role) => ({
              value: role,
              label: t(`wsPeople.does.${role as Exclude<Role, 'guest'>}`),
            }))}
          />
        ) : null}
        <p className={changesRole ? 'text-sm text-fg-muted' : undefined}>
          {t(`wsPeople.help.${given as Exclude<Role, 'guest'>}`)}
        </p>
        {given !== member.role && raising.length ? (
          <p className="text-sm">{t('wsPeople.origin.roleBy', { groups: join(raising) })}</p>
        ) : null}
        {self && sole ? (
          <p className="text-sm text-fg-muted">{t('wsPeople.person.onlyOwner')}</p>
        ) : null}
        {!runs && inside && apart.length ? (
          <p className="text-sm">
            {apart
              .map((entry) =>
                t(`wsPeople.person.apart.${entry.role}`, { projects: naming(entry.in) }),
              )
              .join(' ')}
          </p>
        ) : null}
        <p className="text-sm wrap-anywhere text-fg-muted">{member.email}</p>
      </Pair>

      <Pair title={t(`wsPeople.projects.title.${voice}`)}>
        {!member.account_active ? (
          <p>{t('wsPeople.projects.blocked')}</p>
        ) : !inside ? (
          <p>{t('wsPeople.projects.suspended')}</p>
        ) : runs ? (
          <p>{t('wsPeople.projects.manages')}</p>
        ) : touches ? (
          <ReachEditor
            line={line}
            name={name}
            now={now}
            read={reachRead(person)}
            draft={draft}
            onDraft={onDraft}
            projects={projects}
            grouped={projects.filter((project) =>
              person.access?.projects.some(
                (grant) => grant.project_id === project.id && grant.group_ids?.length,
              ),
            )}
            onSave={update}
          />
        ) : seen.length ? (
          <ul className="flex flex-wrap gap-x-4 gap-y-1.5">
            {seen.map((project) => (
              <li key={project.id} className="inline-flex min-w-0 items-center gap-2">
                <ProjectMark project={project} />
                <span className="min-w-0 wrap-anywhere">{project.name}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p>{t('wsPeople.projects.none')}</p>
        )}
      </Pair>

      {inside && !runs && person.access?.groups ? (
        <Origins person={person} projects={seen} groups={groups} may={touches} line={line} />
      ) : null}
      {mineGroups.length ? (
        <Pair title={t('wsPeople.origin.titleGroups')}>
          <LongItems label={t('wsPeople.origin.titleGroups')} of={mineGroups} more="projects">
            {(group) => {
              const place = person.access?.groups?.find((one) => one.group_id === group.id)
              return (
                <Item
                  key={group.id}
                  title={group.name}
                  sub={
                    [
                      place?.is_responsible ? t('wsPeople.origin.responsible') : null,
                      place?.ends_on ? until(place.ends_on) : null,
                    ]
                      .filter(Boolean)
                      .join(', ') || undefined
                  }
                  end={
                    <Button size="sm" variant="ghost" asChild className={touch}>
                      <Link
                        to={{ search: `?open=group:${group.id}` }}
                        aria-label={t('wsPeople.origin.groupOpen', { group: group.name })}
                      >
                        {t('wsPeople.origin.see')}
                      </Link>
                    </Button>
                  }
                />
              )
            }}
          </LongItems>
        </Pair>
      ) : null}

      {inside && levels.length ? (
        <Pair title={t('wsPeople.limit.title')}>
          {changesRole && member.role !== 'owner' ? (
            <>
              <LimitChoice
                levels={levels}
                value={givenRank}
                mine={mine}
                disabled={saving}
                onChoose={changeLimit}
              >
                {t(runs ? 'wsPeople.limit.inside' : 'wsPeople.limit.insideThose', {
                  sentence: limit(givenRank, levels, voice),
                })}
              </LimitChoice>
              {member.clearance_rank > givenRank ? (
                <p className="text-sm">
                  {t('wsPeople.origin.limitBy', {
                    sentence: limit(member.clearance_rank, levels, voice),
                  })}
                </p>
              ) : null}
              {runs ? null : (
                <p className="text-sm text-warning-text empty:hidden">
                  <LimitClash
                    projects={seenBy(draft?.reach ?? now, projects)}
                    levels={levels}
                    rank={member.clearance_rank}
                    mine={mine}
                    voice="sees"
                    disabled={saving}
                    onRaise={changeLimit}
                  />
                </p>
              )}
            </>
          ) : (
            <p className="first-letter:uppercase">{limit(member.clearance_rank, levels, voice)}.</p>
          )}
        </Pair>
      ) : null}

      {touches && inside && !runs ? (
        <Pair title={t('wsPeople.external.title')}>
          <Checkbox
            checked={member.is_external}
            disabled={saving || (!member.is_external && now.all)}
            onCheckedChange={(on) => {
              const is_external = on === true
              void save(() => update({ is_external }), {
                undo: () => update({ is_external: !is_external }),
                keepOpen: true,
              })
            }}
            label={t('wsPeople.external.label')}
            className="min-h-8.5 justify-self-start max-[760px]:min-h-11"
          />
          <p className="text-sm text-pretty text-fg-muted">
            {t(`wsPeople.external.${member.is_external ? 'on' : now.all ? 'first' : 'off'}`)}
          </p>
        </Pair>
      ) : null}

      {touches && inside && member.role !== 'owner' ? (
        <Pair title={t('wsPeople.ends.title')}>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 [&>button:first-child]:-ml-2.5">
            {stay ? null : <span>{t('wsPeople.ends.never')}</span>}
            <Until
              value={stay}
              of={member.name}
              zone={workspace.time_zone}
              disabled={saving}
              onChange={(ends_on) =>
                void save(() => update({ ends_on }), {
                  undo: () => update({ ends_on: stay }),
                  keepOpen: true,
                })
              }
            />
          </div>
          <p className="text-sm text-pretty text-fg-muted">{t('wsPeople.ends.help')}</p>
        </Pair>
      ) : null}

      {inside && !runs && !member.is_external && (workspace.role === 'owner' || duties.length) ? (
        <Pair title={t('wsPeople.duties.title')}>
          {workspace.role === 'owner' && !self ? (
            DUTIES.map((duty) => (
              <div key={duty}>
                <Checkbox
                  checked={duties.includes(duty)}
                  disabled={saving}
                  onCheckedChange={(on) => {
                    const next = duties.filter((one) => one !== duty)
                    if (on === true) next.push(duty)
                    void save(() => update({ duties: next }), {
                      undo: () => update({ duties }),
                      keepOpen: true,
                    })
                  }}
                  label={t(`wsPeople.duties.${duty}.name`)}
                  className="min-h-8.5 justify-self-start max-[760px]:min-h-11"
                />
                <p className="pl-6.5 text-sm text-pretty text-fg-muted">
                  {t(`wsPeople.duties.${duty}.does`)}
                </p>
              </div>
            ))
          ) : (
            <ul className="grid gap-1.5">
              {duties.map((duty) => (
                <li key={duty}>
                  {t(`wsPeople.duties.${duty}.name`)}
                  <span className="block text-sm text-pretty text-fg-muted">
                    {t(`wsPeople.duties.${duty}.does`)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Pair>
      ) : null}

      {others || self ? (
        <Pair>
          <div className="flex flex-wrap items-center gap-2">
            {self ? (
              <Button
                size="sm"
                className={cn('text-danger-text', touch)}
                onClick={() =>
                  sole
                    ? setStuck(true)
                    : setQuestion({
                        title: t('wsPeople.ask.leave.title', { workspace: label }),
                        body: t('wsPeople.ask.leave.body'),
                        ok: t('wsPeople.person.leave'),
                        danger: true,
                        run: async () => {
                          await drop()
                          await queryClient.invalidateQueries({ queryKey: queryKeys.me })
                          notify({ title: t('wsPeople.ask.leave.done', { workspace: label }) })
                          void navigate(paths.root)
                        },
                      })
                }
              >
                {t('wsPeople.person.leave')}
              </Button>
            ) : (
              <>
                {member.status === 'active' ? (
                  <Button
                    size="sm"
                    className={touch}
                    onClick={() =>
                      setQuestion({
                        title: t('wsPeople.ask.suspend.title', { name }),
                        body: t('wsPeople.ask.suspend.body'),
                        ok: t('wsPeople.person.suspend'),
                        danger: true,
                        run: async () => {
                          await update({ status: 'suspended' })
                          onDraft(undefined)
                          settle()
                        },
                      })
                    }
                  >
                    {t('wsPeople.person.suspend')}
                  </Button>
                ) : (
                  <Button
                    size="sm"
                    className={touch}
                    loading={saving}
                    onClick={() =>
                      void save(() => update({ status: 'active' }), { keepOpen: true })
                    }
                  >
                    {t('wsPeople.person.reactivate')}
                  </Button>
                )}
                {touches ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    className={cn('text-danger-text', touch)}
                    onClick={() =>
                      setQuestion({
                        title: t('wsPeople.ask.remove.title', { name }),
                        body: t('wsPeople.ask.remove.body'),
                        ok: t('wsPeople.person.remove'),
                        danger: true,
                        run: async () => {
                          await drop()
                          notify({
                            title: t('wsPeople.ask.remove.done', { name, workspace: label }),
                          })
                          setOpen(null)
                          await refresh()
                        },
                      })
                    }
                  >
                    {t('wsPeople.person.remove')}
                  </Button>
                ) : null}
              </>
            )}
          </div>
        </Pair>
      ) : null}
      <Asking question={question} onClose={() => setQuestion(null)} />
      <ConfirmDialog
        open={stuck}
        onOpenChange={setStuck}
        title={t('wsPeople.ask.owner.title')}
        confirmLabel={t('wsPeople.ask.owner.ok')}
        cancelLabel={t('page.close')}
        onConfirm={() => setStuck(false)}
      >
        <p>{t('wsPeople.ask.owner.body')}</p>
      </ConfirmDialog>
    </div>
  )
}

/** Every project somebody opens and why: open to everyone, by a group, or given by name. */
function Origins({
  person,
  projects,
  groups,
  may,
  line,
}: {
  person: Person
  projects: ReachProject[]
  groups: AccessGroup[]
  /** Whether who is looking can change when an access ends. */
  may: boolean
  line: string
}) {
  const { t } = useTranslation('settings')
  const { join } = useReachWords()
  const refresh = useRefreshPeople()
  const { save, saving } = useSaveLine(line)
  const workspace = useCurrentWorkspace()
  const { user_id } = person.member
  if (!projects.length) return null

  const setEnd = async (project_id: string, ends_on: string | null) => {
    try {
      await unwrap(
        api.PATCH('/api/v1/projects/{project_id}/members/{user_id}', {
          params: { path: { project_id, user_id } },
          // Not their role, which somebody may have changed since it was read.
          body: { ends_on },
        }),
      )
    } finally {
      await refresh(user_id, project_id)
    }
  }

  return (
    <Pair title={t('wsPeople.origin.title')}>
      <LongItems label={t('wsPeople.origin.title')} of={projects} more="projects">
        {(project) => {
          const grant = person.access?.projects.find((one) => one.project_id === project.id)
          if (!grant) return null
          const through = groups
            .filter((group) => grant.group_ids?.includes(group.id))
            .map((group) => group.name)
          const everyone = isOpen(project) && person.access?.all_projects
          const why = [
            through.length ? t('wsPeople.origin.group', { groups: join(through) }) : null,
            everyone ? t('wsPeople.origin.open') : null,
            grant.added
              ? grant.added_by
                ? t('wsPeople.origin.by', { name: grant.added_by })
                : t('wsPeople.origin.hand')
              : null,
          ].filter(Boolean)
          const end = grant.ends_on ?? null
          return (
            <Item
              key={project.id}
              icon={<ProjectMark project={project} />}
              title={project.name}
              sub={[t(`wsPeople.origin.does.${grant.role as Exclude<Role, 'guest'>}`), ...why].join(
                ', ',
              )}
              end={
                may && grant.added ? (
                  <Until
                    value={end}
                    of={project.name}
                    zone={workspace.time_zone}
                    disabled={saving}
                    onChange={(day) =>
                      void save(() => setEnd(project.id, day), {
                        undo: () => setEnd(project.id, end),
                        keepOpen: true,
                      })
                    }
                  />
                ) : null
              }
            />
          )
        }}
      </LongItems>
    </Pair>
  )
}

/** Runs what was asked, and keeps the question open with the reason when it is refused. */
function Asking({ question, onClose }: { question: Question | null; onClose: () => void }) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>()
  // The words stay while the dialog fades away.
  const [last, setLast] = useState(question)
  if (question && question !== last) setLast(question)
  const shown = question ?? last

  async function confirm() {
    if (!question) return
    setPending(true)
    setError(undefined)
    try {
      await question.run()
      onClose()
    } catch (reason) {
      setError(reason)
    } finally {
      setPending(false)
    }
  }
  return (
    <Ask
      open={question !== null}
      onOpenChange={(open) => {
        if (open) return
        setError(undefined)
        onClose()
      }}
      title={shown?.title}
      confirmLabel={shown?.ok}
      destructive={shown?.danger}
      pending={pending}
      error={error}
      onConfirm={() => void confirm()}
    >
      <p>{shown?.body}</p>
    </Ask>
  )
}

/**
 * The choice of projects has its own "Save": ticking boxes goes through states nobody wants.
 * What changes is said before, with the names of what is lost.
 */
function ReachEditor({
  line,
  name,
  now,
  read,
  draft,
  onDraft,
  projects,
  grouped,
  onSave,
}: {
  line: string
  name: string
  now: Reach
  /** The same as the server has it: a save says what it starts from. */
  read: MemberReach
  draft: Draft | undefined
  onDraft: (draft: Draft | undefined) => void
  projects: ReachProject[]
  /** What their groups open to them, whatever is chosen here. */
  grouped: ReachProject[]
  onSave: (body: Schemas['MemberUpdate']) => Promise<void>
}) {
  const { t } = useTranslation('settings')
  const { naming } = useReachWords()
  const { saves } = usePageState()
  const { save, saving } = useSaveLine(line)
  // The panel is long: the answer to "Save" is where the button was, not only up on the line.
  const [mine, setMine] = useState(false)
  const state = mine ? saves[line] : undefined
  const next = draft?.reach ?? now
  const changed = !sameReach(next, now)
  // An open project taken along is refused if it became private before the save.
  const start: MemberReach = draft?.read ?? {
    ...read,
    open_projects: projects.filter(isOpen).map((project) => project.id),
  }

  async function submit() {
    setMine(true)
    const saved = reachBody(next)
    const done = await save(
      async () => {
        try {
          await onSave({ ...saved, before: start })
        } catch (error) {
          // Somebody else changed them meanwhile: the choice starts again from what is true now.
          if (errorKey(error) === 'memberProjectsChanged') onDraft(undefined)
          throw error
        }
      },
      { undo: () => onSave({ ...reachBody(now), before: saved }), keepOpen: true },
    )
    if (done) onDraft(undefined)
  }

  const opened = (reach: Reach) => {
    const byHand = seenBy(reach, projects)
    return projects.filter((project) => byHand.includes(project) || grouped.includes(project))
  }
  const before = opened(now)
  const after = opened(next)
  const kept = seenBy(now, projects).filter(
    (project) => grouped.includes(project) && !seenBy(next, projects).includes(project),
  )
  const gained = after.filter((project) => !before.includes(project))
  const lost = before.filter((project) => !after.includes(project))
  const empty = !next.all && !after.length
  const sentence = empty
    ? t('wsPeople.projects.pickFor', { name })
    : gained.length && lost.length
      ? t('wsPeople.person.both', { name, gained: naming(gained, 3), lost: naming(lost, 3) })
      : lost.length
        ? t('wsPeople.person.lose', { name, lost: naming(lost) })
        : gained.length
          ? t('wsPeople.person.gain', { name, gained: naming(gained) })
          : t(next.all ? 'wsPeople.person.newToo' : 'wsPeople.person.sameNow')
  const extra = before.filter((project) => !isOpen(project))
  const saved = !now.all
    ? t('wsPeople.person.savedOnly', { name, projects: naming(before) })
    : extra.length
      ? t('wsPeople.person.savedPlus', { name, private: naming(extra) })
      : t('wsPeople.person.savedAll', { name })

  return (
    <>
      <ReachFields
        label={t('wsPeople.projects.title.sees')}
        voice="sees"
        value={next}
        before={now}
        projects={projects}
        disabled={saving}
        onChange={(value) => {
          setMine(false)
          onDraft({ reach: value, read: start })
        }}
      />
      <div role="status" className="empty:hidden">
        {changed ? (
          <div className="mt-1 grid gap-2 rounded-md bg-secondary-soft px-3.5 py-3">
            <p className="text-sm text-pretty">
              {[
                sentence,
                kept.length
                  ? t('wsPeople.origin.kept', { count: kept.length, projects: naming(kept) })
                  : null,
              ]
                .filter(Boolean)
                .join(' ')}
            </p>
            {state?.status === 'failed' ? (
              <p className="text-sm text-danger-text">
                {t('page.notSaved', { reason: errorMessage(state.error) })}
              </p>
            ) : null}
            <div className="flex flex-wrap gap-2">
              {empty ? null : (
                <Button
                  size="sm"
                  variant="primary"
                  loading={saving}
                  className={touch}
                  onClick={() => void submit()}
                >
                  {t('page.save')}
                </Button>
              )}
              <Button
                size="sm"
                variant="ghost"
                disabled={saving}
                className={touch}
                onClick={() => {
                  setMine(false)
                  onDraft(undefined)
                }}
              >
                {t('page.keep')}
              </Button>
            </div>
          </div>
        ) : state?.status === 'saved' && state.undo ? (
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md bg-secondary-soft px-3.5 py-2">
            <p className="min-w-0 flex-1 text-sm text-pretty">{saved}</p>
            <Button size="sm" variant="ghost" className={touch} onClick={state.undo}>
              {t('page.undo')}
            </Button>
          </div>
        ) : null}
      </div>
    </>
  )
}
