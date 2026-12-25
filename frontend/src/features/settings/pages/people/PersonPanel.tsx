import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorKey, errorMessage } from '@/api/errors'
import { queryKeys } from '@/api/hooks'
import type { Level, Role } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { LimitChoice, LimitClash } from '@/features/people/LimitFields'
import { isOpen, sameReach, seenBy, topRank } from '@/features/people/reach'
import type { Reach, ReachProject } from '@/features/people/reach'
import { ProjectMark, ReachFields } from '@/features/people/ReachFields'
import { canManage, grantableRoles, isLastOwner } from '@/features/people/rules'
import { Segments } from '@/features/people/Segments'
import { useReachWords } from '@/features/people/words'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { usePageState, useSaveLine } from '../../lines/context'
import { managersOf } from '../../shell/frame'
import { Ask, touch } from '../pieces'
import {
  firstName,
  isIn,
  personReach,
  reachBody,
  reachRead,
  useRefreshPeople,
  useUpdateMember,
} from './data'
import type { Draft, MemberReach, Person } from './data'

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
  levels,
  me,
  draft,
  onDraft,
}: {
  person: Person
  people: Person[]
  projects: ReachProject[]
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
  const may = canManage(workspace.role, member)
  const changesRole = may && !sole
  const touches = may && !self
  const runs = member.role === 'owner' || member.role === 'admin'
  const inside = isIn(member)
  const now = personReach(person, projects)
  const seen = runs ? projects : seenBy(now, projects)
  const mine = workspace.clearance_rank
  const voice = self ? 'you' : 'sees'

  /** Asked first, so the answer to a refusal is in the question itself. */
  const settle = (undo?: () => Promise<unknown>) =>
    void save(() => Promise.resolve(), { undo, keepOpen: true })

  function changeRole(role: Role) {
    const body: Schemas['MemberUpdate'] = { role }
    // An owner reads everything: who stops being one starts from the highest level there is.
    if (member.role === 'owner') body.clearance_rank = topRank(levels)
    const back = self ? undefined : () => update({ role: member.role })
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
    const back = member.clearance_rank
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
            value={member.role}
            disabled={saving}
            onChoose={changeRole}
            options={grantableRoles(workspace.role).map((role) => ({
              value: role,
              label: t(`wsPeople.does.${role as Exclude<Role, 'guest'>}`),
            }))}
          />
        ) : null}
        <p className={changesRole ? 'text-sm text-fg-muted' : undefined}>
          {t(`wsPeople.help.${member.role as Exclude<Role, 'guest'>}`)}
        </p>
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

      {inside && levels.length ? (
        <Pair title={t('wsPeople.limit.title')}>
          {changesRole && member.role !== 'owner' ? (
            <>
              <LimitChoice
                levels={levels}
                value={member.clearance_rank}
                mine={mine}
                disabled={saving}
                onChoose={changeLimit}
              >
                {t(runs ? 'wsPeople.limit.inside' : 'wsPeople.limit.insideThose', {
                  sentence: limit(member.clearance_rank, levels, voice),
                })}
              </LimitChoice>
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

      {touches || self ? (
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

function Pair({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <div className="grid gap-x-4 gap-y-1.5 min-[761px]:@min-[701px]/settings:grid-cols-[var(--line-name)_minmax(0,1fr)]">
      <p className="pt-0.5 text-sm font-semibold empty:hidden min-[761px]:@min-[701px]/settings:pl-8.5 min-[761px]:@min-[701px]/settings:empty:block">
        {title}
      </p>
      <div className="grid min-w-0 content-start gap-1.5">{children}</div>
    </div>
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

  const before = seenBy(now, projects)
  const after = seenBy(next, projects)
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
            <p className="text-sm text-pretty">{sentence}</p>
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
