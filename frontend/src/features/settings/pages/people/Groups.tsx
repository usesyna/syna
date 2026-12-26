import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, Star, UsersRound } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorKey, errorMessage } from '@/api/errors'
import { hasDuty, isAdminRole, useLevels } from '@/api/hooks'
import type { Level } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { PeoplePicker } from '@/features/conversations/manage/PeoplePicker'
import { usePeopleDirectory } from '@/features/conversations/people'
import { useMembers } from '@/features/people/api'
import type { Member } from '@/features/people/api'
import {
  groupsKey,
  onto,
  useChangeWords,
  useGroups,
  useRefreshGroups,
} from '@/features/people/groups'
import type { GroupChange, GroupDraft, GroupState, PeopleGroup } from '@/features/people/groups'
import type { ReachProject } from '@/features/people/reach'
import { canManage } from '@/features/people/rules'
import { ProjectMark } from '@/features/people/ReachFields'
import { Segments } from '@/features/people/Segments'
import { Until } from '@/features/people/Until'
import { useReachProjects, useReachWords } from '@/features/people/words'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { usePageState, useSaveLine } from '../../lines/context'
import { Help } from '../../lines/controls'
import { LineList, Section, Thing } from '../../lines/Line'
import { Ask, Item, LineFailed, LongItems, Pair, touch } from '../pieces'
import { isIn, usePeople } from './data'

type ProjectRole = PeopleGroup['projects'][number]['role']
const ROLES: ProjectRole[] = ['viewer', 'editor', 'admin']

/** The groups of people and what each one opens. */
export function Groups() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const { manager } = usePeople()
  const groups = useGroups(workspace.id)
  const projects = useReachProjects(workspace.id).data
  const { naming } = useReachWords()
  const [params, setParams] = useSearchParams()
  const [creating, setCreating] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, GroupDraft | undefined>>({})
  if (groups.isError) return <LineFailed id="ws.teams" query={groups} />
  const list = groups.data
  // Who looks after no group has nothing to do here.
  if (!manager && !list?.length) return null
  return (
    <>
      <LineList
        id="ws.teams"
        value={
          list &&
          (list.length
            ? t('wsPeople.groups.count', { count: list.length })
            : t('wsPeople.groups.none'))
        }
      >
        <Section
          title={t('wsPeople.groups.title')}
          actions={
            manager ? (
              <Button size="sm" className={touch} onClick={() => setCreating(true)}>
                <Plus aria-hidden />
                {t('wsPeople.groups.new')}
              </Button>
            ) : undefined
          }
        >
          {!list ? (
            <ListLoading rows={2} />
          ) : list.length ? (
            <div>
              {list.map((group) => {
                const opened = (projects ?? []).filter((project) =>
                  group.projects.some((one) => one.project_id === project.id),
                )
                return (
                  <Thing
                    key={group.id}
                    id={`group:${group.id}`}
                    full
                    icon={<UsersRound aria-hidden className="size-4 text-fg-subtle" />}
                    name={group.name}
                    value={
                      <span className="font-regular text-fg">
                        {t('wsPeople.people.total', { count: group.people.length })},{' '}
                        <span className="text-fg-muted">
                          {opened.length
                            ? t('wsPeople.groups.opens', { projects: naming(opened, 3) })
                            : t('wsPeople.groups.opensNothing')}
                        </span>
                      </span>
                    }
                  >
                    <GroupPanel
                      group={group}
                      draft={drafts[group.id]}
                      onDraft={(draft) =>
                        setDrafts((current) => ({ ...current, [group.id]: draft }))
                      }
                    />
                  </Thing>
                )
              })}
            </div>
          ) : (
            <Help className="py-2">{t('wsPeople.groups.empty')}</Help>
          )}
        </Section>
      </LineList>
      {creating ? (
        <NewGroup
          onClose={(made) => {
            setCreating(false)
            if (!made) return
            const next = new URLSearchParams(params)
            next.set('open', `group:${made}`)
            setParams(next, { preventScrollReset: true })
          }}
        />
      ) : null}
    </>
  )
}

/** What the server is told of a group: all of it, as it should be. */
const stateOf = (group: PeopleGroup): GroupState => ({
  name: group.name,
  people: group.people.map(({ user_id, is_responsible, ends_on }) => ({
    user_id,
    is_responsible,
    ends_on,
  })),
  role: group.role,
  clearance_rank: group.clearance_rank,
  projects: group.projects,
  people_duty_adds: group.people_duty_adds,
})

const same = (a: GroupState, b: GroupState) => {
  const key = (state: GroupState) =>
    JSON.stringify([
      state.name,
      state.role ?? null,
      state.clearance_rank ?? null,
      state.people
        .map((one) => [one.user_id, one.is_responsible ?? false, one.ends_on ?? null])
        .sort(),
      (state.projects ?? []).map((one) => [one.project_id, one.role]).sort(),
      state.people_duty_adds ?? null,
    ])
  return key(a) === key(b)
}

function preview(
  workspaceId: string,
  group: Pick<PeopleGroup, 'id' | 'revision'>,
  state: GroupState,
) {
  return unwrap(
    api.POST('/api/v1/workspaces/{workspace_id}/groups/{group_id}/preview', {
      params: { path: { workspace_id: workspaceId, group_id: group.id } },
      body: { ...state, revision: group.revision },
    }),
  )
}

/** Changes are kept aside until "Save", which says who gains and who loses what. */
function GroupPanel({
  group,
  draft: kept,
  onDraft,
}: {
  group: PeopleGroup
  draft: GroupDraft | undefined
  onDraft: (draft: GroupDraft | undefined) => void
}) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const { me, people } = usePeople()
  const members = useMembers(workspace.id).data
  const levels = useLevels(workspace.id).data ?? []
  const projects = useReachProjects(workspace.id).data ?? []
  const { join } = useReachWords()
  const [deleting, setDeleting] = useState(false)
  const now = stateOf(group)
  // What the changes began from: the group may have been saved by somebody else since.
  const base = kept?.base ?? now
  const state = kept?.state ?? now
  const all = group.manages === 'all'
  const change = (part: Partial<GroupState>) => {
    const next = { ...state, ...part }
    onDraft(
      same(next, base)
        ? undefined
        : { base, revision: kept?.revision ?? group.revision, state: next },
    )
  }

  const known = new Map(group.people.map((one) => [one.user_id, one]))
  const nameOf = (userId: string) =>
    members?.find((member) => member.user_id === userId)?.name ?? known.get(userId)?.name
  // Who comes from outside manages no project: a group has them, or it gives that.
  const managing = state.projects?.some((one) => one.role === 'admin')
  const withExternal = state.people.some(
    (one) => members?.find((member) => member.user_id === one.user_id)?.is_external,
  )
  // Who looks after the people moves nobody who runs the workspace or a part of it.
  const movable = (member: Member) =>
    !hasDuty(workspace, 'people') ||
    isAdminRole(workspace.role) ||
    canManage(
      workspace,
      member,
      people?.find((one) => one.member.user_id === member.user_id)?.access?.duties,
    )
  const candidates = (members ?? []).filter(
    (member) =>
      movable(member) &&
      isIn(member) &&
      member.role !== 'guest' &&
      !(managing && member.is_external) &&
      !state.people.some((one) => one.user_id === member.user_id) &&
      // Nobody but an owner puts themselves in a group.
      (member.user_id !== me || workspace.role === 'owner'),
  )
  // Taken out by mistake, somebody goes back where they were.
  const removed = candidates.filter((member) => known.has(member.user_id))
  const setPerson = (userId: string, part: Partial<GroupState['people'][number]>) =>
    change({
      people: state.people.map((one) => (one.user_id === userId ? { ...one, ...part } : one)),
    })

  const opened = state.projects ?? []
  const closed = projects.filter((project) => !opened.some((one) => one.project_id === project.id))
  const unknown = opened.filter((one) => !projects.some((project) => project.id === one.project_id))
  const level = levels.find((item) => item.rank === state.clearance_rank)

  return (
    <div className="grid gap-5 pt-1">
      {all ? (
        <Pair title={t('wsPeople.groups.name')}>
          <Input
            aria-label={t('wsPeople.groups.name')}
            value={state.name}
            maxLength={60}
            autoComplete="off"
            onChange={(event) => change({ name: event.target.value })}
            className="max-w-80 max-[760px]:h-11"
          />
          <p className="text-sm text-fg-muted">
            {t('wsPeople.groups.mention', { name: group.mention })}
          </p>
        </Pair>
      ) : null}

      <Pair title={t('wsPeople.groups.people')}>
        {state.people.length ? (
          <LongItems label={t('wsPeople.groups.people')} of={state.people} more="people">
            {(one) => {
              const name = nameOf(one.user_id) ?? ''
              const own = one.user_id === me
              // Who is responsible changes neither the others who are, nor their own place.
              const member = members?.find((item) => item.user_id === one.user_id)
              const may = all || (!one.is_responsible && !own && (!member || movable(member)))
              return (
                <Item
                  key={one.user_id}
                  icon={<Avatar name={name} userId={one.user_id} decorative />}
                  title={name}
                  sub={
                    known.get(one.user_id)?.has_access === false
                      ? t('wsPeople.groups.suspended')
                      : one.is_responsible
                        ? t('wsPeople.groups.leads')
                        : undefined
                  }
                  end={
                    may ? (
                      <>
                        <Until
                          value={one.ends_on ?? null}
                          of={name}
                          zone={workspace.time_zone}
                          onChange={(ends_on) => setPerson(one.user_id, { ends_on })}
                        />
                        {all && !member?.is_external ? (
                          <IconButton
                            className={touch}
                            aria-pressed={Boolean(one.is_responsible)}
                            label={t(
                              one.is_responsible
                                ? 'wsPeople.groups.leadOff'
                                : 'wsPeople.groups.leadOn',
                              { name },
                            )}
                            icon={
                              <Star
                                aria-hidden
                                className={cn(
                                  'size-4',
                                  one.is_responsible && 'fill-current text-secondary-text',
                                )}
                              />
                            }
                            onClick={() =>
                              setPerson(one.user_id, { is_responsible: !one.is_responsible })
                            }
                          />
                        ) : null}
                        <Button
                          size="sm"
                          variant="ghost"
                          className={touch}
                          aria-label={t('wsPeople.groups.removeNamed', {
                            name,
                            group: group.name,
                          })}
                          onClick={() =>
                            change({
                              people: state.people.filter((item) => item.user_id !== one.user_id),
                            })
                          }
                        >
                          {t('wsPeople.groups.remove')}
                        </Button>
                      </>
                    ) : null
                  }
                />
              )
            }}
          </LongItems>
        ) : (
          <p className="text-fg-muted">{t('wsPeople.groups.noPeople')}</p>
        )}
        {group.adds ? null : (
          <p className="text-sm text-pretty text-fg-muted">{t('wsPeople.groups.needsOwner')}</p>
        )}
        <AddOne
          label={t('wsPeople.groups.add')}
          options={(group.adds ? candidates : removed).map((member) => ({
            value: member.user_id,
            label: member.name,
          }))}
          onAdd={(user_id) =>
            change({
              people: [
                ...state.people,
                // Put back, they keep the place they had.
                base.people.find((one) => one.user_id === user_id) ?? {
                  user_id,
                  is_responsible: false,
                  ends_on: null,
                },
              ],
            })
          }
        />
        {all && state.people.length ? (
          <p className="text-sm text-pretty text-fg-muted">{t('wsPeople.groups.leadHelp')}</p>
        ) : null}
      </Pair>

      <Pair title={t('wsPeople.groups.opensTitle')}>
        {opened.length ? (
          <LongItems
            label={t('wsPeople.groups.opensTitle')}
            of={projects.filter((project) => opened.some((one) => one.project_id === project.id))}
            more="projects"
          >
            {(project: ReachProject) => {
              const { role } = opened.find((one) => one.project_id === project.id)!
              const rest = opened.filter((one) => one.project_id !== project.id)
              return (
                <Item
                  key={project.id}
                  icon={<ProjectMark project={project} />}
                  title={project.name}
                  end={
                    all ? (
                      <>
                        <Select
                          aria-label={t('wsPeople.groups.can', { project: project.name })}
                          value={role}
                          onChange={(event) =>
                            change({
                              projects: [
                                ...rest,
                                { project_id: project.id, role: event.target.value as ProjectRole },
                              ],
                            })
                          }
                          className="w-36"
                        >
                          {ROLES.filter(
                            (one) => one !== 'admin' || role === one || !withExternal,
                          ).map((one) => (
                            <option key={one} value={one}>
                              {t(`wsPeople.does.${one}`)}
                            </option>
                          ))}
                        </Select>
                        <Button
                          size="sm"
                          variant="ghost"
                          className={touch}
                          aria-label={t('wsPeople.groups.removeNamed', {
                            name: project.name,
                            group: group.name,
                          })}
                          onClick={() => change({ projects: rest })}
                        >
                          {t('wsPeople.groups.remove')}
                        </Button>
                      </>
                    ) : (
                      <span className="text-sm text-fg-muted">{t(`wsPeople.does.${role}`)}</span>
                    )
                  }
                />
              )
            }}
          </LongItems>
        ) : (
          <p className="text-fg-muted first-letter:uppercase">
            {t('wsPeople.groups.opensNothing')}
          </p>
        )}
        {unknown.length + group.hidden_projects ? (
          <p className="text-sm text-fg-muted">
            {t('wsPeople.groups.unknown', { count: unknown.length + group.hidden_projects })}
          </p>
        ) : null}
        {group.allows.length ? (
          <p className="text-sm text-pretty">
            {t('wsPeople.groups.allows', {
              actions: join(group.allows.map((action) => t(`wsAllowed.what.${action}`))),
            })}
          </p>
        ) : null}
        {all ? (
          <AddOne
            label={t('wsPeople.groups.addProject')}
            options={closed.map((project) => ({ value: project.id, label: project.name }))}
            onAdd={(project_id) =>
              change({ projects: [...opened, { project_id, role: 'viewer' }] })
            }
          />
        ) : null}
      </Pair>

      {all ? (
        <>
          <Pair title={t('wsPeople.groups.space')}>
            <Segments
              label={t('wsPeople.groups.space')}
              value={state.role === 'editor' ? 'editor' : 'none'}
              onChoose={(value) => change({ role: value === 'editor' ? 'editor' : null })}
              options={[
                { value: 'none', label: t('wsPeople.groups.spaceNone') },
                { value: 'editor', label: t('wsPeople.groups.spaceEditor') },
              ]}
            />
            <p className="text-sm text-pretty text-fg-muted">
              {t(`wsPeople.groups.spaceHelp.${state.role === 'editor' ? 'editor' : 'none'}`)}
            </p>
          </Pair>
          {levels.length > 1 ? (
            <Pair title={t('wsPeople.groups.limit')}>
              <Segments
                label={t('wsPeople.groups.limit')}
                value={state.clearance_rank == null ? 'none' : String(state.clearance_rank)}
                onChoose={(value) =>
                  change({ clearance_rank: value === 'none' ? null : Number(value) })
                }
                options={[
                  { value: 'none', label: t('wsPeople.groups.limitNone') },
                  // The lowest level is read by everybody.
                  ...levels.slice(1).map((item: Level) => ({
                    value: String(item.rank),
                    label: levelName(item, tCommon),
                    blocked:
                      item.rank > workspace.clearance_rank && item.rank !== state.clearance_rank
                        ? t('wsPeople.limit.above')
                        : undefined,
                  })),
                ]}
              />
              <p className="text-sm text-pretty text-fg-muted">
                {level
                  ? t('wsPeople.groups.limitHelp.some', { level: levelName(level, tCommon) })
                  : t('wsPeople.groups.limitHelp.none')}
              </p>
            </Pair>
          ) : null}
          {state.people_duty_adds != null ? (
            <Pair title={t('wsPeople.groups.duty')}>
              <Checkbox
                checked={state.people_duty_adds}
                disabled={workspace.role !== 'owner'}
                onCheckedChange={(on) => change({ people_duty_adds: on === true })}
                label={t('wsPeople.groups.dutyAdds')}
                className="min-h-8.5 justify-self-start max-[760px]:min-h-11"
              />
              <p className="text-sm text-pretty text-fg-muted">{t('wsPeople.groups.dutyHelp')}</p>
            </Pair>
          ) : null}
        </>
      ) : null}

      {kept ? (
        <Pair>
          <Changes group={group} draft={kept} nameOf={nameOf} levels={levels} onDraft={onDraft} />
        </Pair>
      ) : all ? (
        <Pair>
          <div>
            <Button
              size="sm"
              variant="ghost"
              className={cn('text-danger-text', touch)}
              onClick={() => setDeleting(true)}
            >
              {t('wsPeople.groups.delete')}
            </Button>
          </div>
        </Pair>
      ) : null}
      {deleting ? (
        <DeleteGroup
          group={group}
          nameOf={nameOf}
          levels={levels}
          onClose={() => setDeleting(false)}
        />
      ) : null}
    </div>
  )
}

/** One more person or project, chosen from a list. */
function AddOne({
  label,
  options,
  onAdd,
}: {
  label: string
  options: { value: string; label: string }[]
  onAdd: (value: string) => void
}) {
  if (!options.length) return null
  return (
    <Select
      aria-label={label}
      value=""
      onChange={(event) => onAdd(event.target.value)}
      className="mt-1 w-60 max-w-full"
    >
      <option value="" disabled>
        {label}
      </option>
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </Select>
  )
}

function Changes({
  group,
  draft,
  nameOf,
  levels,
  onDraft,
}: {
  group: PeopleGroup
  draft: GroupDraft
  nameOf: (userId: string) => string | undefined
  levels: Level[]
  onDraft: (draft: GroupDraft | undefined) => void
}) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const refresh = useRefreshGroups(workspace.id)
  const words = useChangeWords(nameOf, levels)
  const line = `group:${group.id}`
  const { save, saving } = useSaveLine(line)
  const { saves } = usePageState()
  const [tried, setTried] = useState(false)
  const failed = tried && saves[line]?.status === 'failed' ? saves[line] : null
  const { revision, state } = draft
  const ready = { ...state, name: state.name.trim() }
  const stale = !saving && group.revision !== revision
  const change = useQuery({
    queryKey: [...groupsKey(workspace.id), group.id, 'preview', revision, ready],
    queryFn: async () => {
      try {
        return await preview(workspace.id, { id: group.id, revision }, ready)
      } catch (error) {
        // Read again, it says that somebody else changed it.
        if (errorKey(error) === 'groupChanged')
          void queryClient.invalidateQueries({ queryKey: groupsKey(workspace.id), exact: true })
        throw error
      }
    },
    // While it is saved the group changes under the question.
    enabled: Boolean(ready.name) && !saving && !stale,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  })
  const again = failed && errorKey(failed.error) === 'groupConfirm'

  async function submit(confirm: string | null) {
    setTried(true)
    const done = await save(
      async () => {
        try {
          await unwrap(
            api.PUT('/api/v1/workspaces/{workspace_id}/groups/{group_id}', {
              params: { path: { workspace_id: workspace.id, group_id: group.id } },
              body: { ...ready, revision, confirm },
            }),
          )
        } catch (error) {
          // The answer shown is no longer the one of the server: it is asked for again.
          await change.refetch()
          if (errorKey(error) === 'groupChanged') {
            await queryClient.invalidateQueries({ queryKey: groupsKey(workspace.id) })
          }
          throw error
        }
        await refresh()
      },
      { keepOpen: true, explained: (error) => errorKey(error) === 'groupChanged' },
    )
    if (done) onDraft(undefined)
  }

  const effects = change.data && words(change.data)
  if (stale) {
    const now = stateOf(group)
    const both = onto(draft, now)
    return (
      <div role="status" className="grid gap-2 rounded-md bg-secondary-soft px-3.5 py-3">
        <p className="text-sm text-pretty">{t('wsPeople.groups.changed')}</p>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="primary"
            className={touch}
            onClick={() =>
              onDraft(
                same(both, now) ? undefined : { base: now, revision: group.revision, state: both },
              )
            }
          >
            {t('wsPeople.groups.merge')}
          </Button>
          <Button size="sm" variant="ghost" className={touch} onClick={() => onDraft(undefined)}>
            {t('wsPeople.groups.drop')}
          </Button>
        </div>
      </div>
    )
  }
  return (
    <div role="status" className="grid gap-2 rounded-md bg-secondary-soft px-3.5 py-3">
      {!ready.name ? (
        <p className="text-sm text-danger-text">{t('wsChat.groups.nameRequired')}</p>
      ) : change.isError ? (
        <p className="text-sm text-danger-text">{errorMessage(change.error)}</p>
      ) : !effects ? (
        <p className="text-sm text-fg-muted">{t('wsPeople.groups.check')}</p>
      ) : (
        <Effects effects={effects} />
      )}
      {failed && !change.isFetching ? (
        <p className="text-sm text-danger-text">
          {again
            ? t('wsPeople.groups.again')
            : t('page.notSaved', { reason: errorMessage(failed.error) })}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          variant="primary"
          className={touch}
          loading={saving}
          disabled={!change.data || change.isFetching}
          onClick={() => void submit(change.data?.confirm ?? null)}
        >
          {t('page.save')}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className={touch}
          disabled={saving}
          onClick={() => onDraft(undefined)}
        >
          {t('page.keep')}
        </Button>
      </div>
    </div>
  )
}

function Effects({ effects }: { effects: { gains: boolean; text: string }[] }) {
  const { t } = useTranslation('settings')
  if (!effects.length) return <p className="text-sm">{t('wsPeople.groups.same')}</p>
  return (
    <ul className="grid gap-1 text-sm text-pretty">
      {effects.map(({ text }) => (
        <li key={text}>{text}</li>
      ))}
    </ul>
  )
}

function DeleteGroup({
  group,
  nameOf,
  levels,
  onClose,
}: {
  group: PeopleGroup
  nameOf: (userId: string) => string | undefined
  levels: Level[]
  onClose: () => void
}) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const refresh = useRefreshGroups(workspace.id)
  const words = useChangeWords(nameOf, levels)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>()
  // Without the group nobody has anything from it: the same as a group that gives nothing.
  const nothing = useMemo<GroupState>(
    () => ({ ...stateOf(group), role: null, clearance_rank: null, projects: [] }),
    [group],
  )
  const change = useQuery<GroupChange>({
    queryKey: [...groupsKey(workspace.id), group.id, 'delete', group.revision],
    queryFn: () => preview(workspace.id, group, nothing),
    retry: false,
    staleTime: 0,
    gcTime: 0,
  })
  const effects = change.data && words(change.data)

  async function confirm() {
    setPending(true)
    setError(undefined)
    try {
      await unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/groups/{group_id}', {
          params: {
            path: { workspace_id: workspace.id, group_id: group.id },
            query: { confirm: change.data?.confirm ?? undefined },
          },
        }),
      )
      onClose()
      notify({ title: t('wsPeople.groups.deleted') })
      await refresh()
    } catch (reason) {
      setError(reason)
      await change.refetch()
    } finally {
      setPending(false)
    }
  }

  return (
    <Ask
      open
      onOpenChange={(open) => (open ? null : onClose())}
      title={t('wsPeople.groups.deleteTitle', { group: group.name })}
      confirmLabel={t('wsPeople.groups.delete')}
      destructive
      pending={pending || change.isPending}
      error={error ?? change.error ?? undefined}
      onConfirm={() => void confirm()}
    >
      {!effects ? (
        <p>{t('wsPeople.groups.check')}</p>
      ) : effects.length ? (
        <Effects effects={effects} />
      ) : (
        <p>{t('wsPeople.groups.deleteBody')}</p>
      )}
      <p className="mt-2">{t('wsPeople.groups.deleteAfter', { name: group.mention })}</p>
    </Ask>
  )
}

function NewGroup({ onClose }: { onClose: (made?: string) => void }) {
  const { t } = useTranslation('settings')
  const { t: tChat } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const refresh = useRefreshGroups(workspace.id)
  const [name, setName] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const [touched, setTouched] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>()

  async function submit(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (!name.trim() || pending) return
    setPending(true)
    setError(undefined)
    try {
      const made = await unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/groups', {
          params: { path: { workspace_id: workspace.id } },
          body: { name: name.trim(), user_ids: chosen },
        }),
      )
      await refresh()
      onClose(made.id)
    } catch (reason) {
      setError(reason)
      setPending(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-110" aria-describedby={undefined}>
        <DialogHeader title={t('wsPeople.groups.new')} />
        <form onSubmit={(event) => void submit(event)} noValidate>
          <DialogBody className="grid gap-4 space-y-0 text-fg">
            {error ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
            <FormField
              label={t('wsPeople.groups.name')}
              help={t('wsPeople.groups.nameHelp')}
              error={touched && !name.trim() ? t('wsChat.groups.nameRequired') : null}
            >
              <Input
                autoFocus
                value={name}
                maxLength={60}
                autoComplete="off"
                placeholder={t('wsPeople.groups.nameExample')}
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
            <div className="grid gap-1.5">
              <p className="text-sm font-semibold">
                {t('wsPeople.groups.people')}{' '}
                <span className="font-regular text-fg-subtle">
                  {tChat('groups.people', { count: chosen.length })}
                </span>
              </p>
              <PeoplePicker
                people={people}
                selected={chosen}
                autoFocus={false}
                label={t('wsPeople.groups.choose')}
                onToggle={(id) =>
                  setChosen(
                    chosen.includes(id) ? chosen.filter((item) => item !== id) : [...chosen, id],
                  )
                }
              />
              <p className="text-sm text-fg-muted">{t('wsPeople.groups.nothingYet')}</p>
            </div>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost" className={touch}>
                {t('page.cancel')}
              </Button>
            </DialogClose>
            <Button type="submit" variant="primary" className={touch} loading={pending}>
              {t('wsPeople.groups.create')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
