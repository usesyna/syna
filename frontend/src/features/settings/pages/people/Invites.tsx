import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Mail } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
import { isAdminRole, useLevels } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { peopleKeys, useInvites, useMembers } from '@/features/people/api'
import type { Invite } from '@/features/people/api'
import { useGroups } from '@/features/people/groups'
import { isOpen, seenBy } from '@/features/people/reach'
import type { ReachProject } from '@/features/people/reach'
import { memberLabel } from '@/features/people/rules'
import { RegenerateDialog } from '@/features/people/RegenerateDialog'
import { useReachProjects, useReachWords } from '@/features/people/words'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { usePageState } from '../../lines/context'
import { Line, LineList, Thing } from '../../lines/Line'
import { Ask, LineFailed, touch } from '../pieces'

/** Whole days from today to the day it expires, as a calendar counts them. */
function daysLeft(iso: string): number {
  const day = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate())
  const time = day(new Date(iso)).getTime() - day(new Date()).getTime()
  return Math.max(0, Math.round(time / 86_400_000))
}

const isExpired = (iso: string) => new Date(iso) <= new Date()

/** The people invited who have not joined yet. Drawn only for who manages the workspace. */
export function Invites() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const invites = useInvites(workspace.id)
  const projects = useReachProjects(workspace.id)
  const [renewing, setRenewing] = useState<Invite | null>(null)
  const [withdrawing, setWithdrawing] = useState<Invite | null>(null)
  if (invites.isError) return <LineFailed id="ws.invites" query={invites} />
  const count = invites.data?.length
  const soon = invites.data?.some((invite) => daysLeft(invite.expires_at) === 1)
  return (
    <>
      <LineList
        id="ws.invites"
        value={
          count === undefined
            ? undefined
            : count
              ? [t('wsPeople.invites.count', { count }), soon ? t('wsPeople.invites.soon') : null]
                  .filter(Boolean)
                  .join(', ')
              : t('wsPeople.invites.none')
        }
      >
        {invites.data?.length ? (
          invites.data.map((invite) => (
            <InviteThing
              key={invite.id}
              invite={invite}
              projects={projects.data}
              onRenew={() => setRenewing(invite)}
              onWithdraw={() => setWithdrawing(invite)}
            />
          ))
        ) : (
          <Line id="ws.invites" value={invites.data && t('wsPeople.invites.none')} fixed />
        )}
      </LineList>
      <RegenerateDialog invite={renewing} onClose={() => setRenewing(null)} />
      <Withdraw invite={withdrawing} onClose={() => setWithdrawing(null)} />
    </>
  )
}

function InviteThing({
  invite,
  projects,
  onRenew,
  onWithdraw,
}: {
  invite: Invite
  projects: ReachProject[] | undefined
  onRenew: () => void
  onWithdraw: () => void
}) {
  const { t, i18n } = useTranslation('settings')
  const { join, naming, reach, limit } = useReachWords()
  const workspace = useCurrentWorkspace()
  const levels = useLevels(workspace.id).data ?? []
  const groups = useGroups(workspace.id).data ?? []
  const inGroups = groups.filter((group) => invite.group_ids?.includes(group.id))
  const left = daysLeft(invite.expires_at)
  const expired = isExpired(invite.expires_at)
  const expires = expired
    ? t('wsPeople.invites.expired')
    : left === 0
      ? t('wsPeople.invites.today')
      : left === 1
        ? t('wsPeople.invites.tomorrow')
        : t('wsPeople.invites.days', { count: left })
  const value = {
    all: invite.all_projects,
    plus: invite.projects,
    only: invite.projects,
  }
  const guest = invite.role === 'guest'
  const runs = invite.role === 'owner' || invite.role === 'admin'
  const seen = seenBy(value, projects ?? [])
  const total = (projects ?? []).filter(
    (project) =>
      seen.includes(project) ||
      inGroups.some((group) => group.projects?.some((one) => one.project_id === project.id)),
  )
  const extra = seen.filter((project) => !isOpen(project))
  const opens = guest
    ? t('wsPeople.guests.help')
    : runs
      ? t('wsPeople.invites.opensEvery')
      : !seen.length
        ? total.length
          ? t('wsPeople.invites.opensOnly', { projects: naming(total, 5) })
          : t('wsPeople.invites.opensNone')
        : !value.all
          ? t('wsPeople.invites.opensOnly', { projects: naming(seen, 5) })
          : extra.length
            ? t('wsPeople.invites.opensPlus', {
                projects: naming(seen.filter(isOpen)),
                private: naming(extra),
              })
            : t('wsPeople.invites.opens', { projects: naming(seen) })
  const date = new Intl.DateTimeFormat(i18n.language, { day: 'numeric', month: 'long' }).format(
    new Date(invite.created_at),
  )
  return (
    <Thing
      id={`invite:${invite.id}`}
      icon={<Mail aria-hidden className="size-4 text-fg-subtle" />}
      name={invite.email}
      value={
        projects ? (
          <span className="font-regular text-fg">
            {invite.role === 'guest'
              ? t('wsPeople.invites.guest', { count: invite.conversation_ids?.length ?? 0 })
              : `${t(`wsPeople.invites.can.${invite.role}`)}, ${reach(invite.role, value, projects, true, total)}`}
            <span className={left < 2 ? 'text-warning-text' : 'text-fg-muted'}>, {expires}</span>
          </span>
        ) : undefined
      }
    >
      <div className="grid gap-3">
        <div className="grid gap-1">
          <p>
            {[
              opens,
              inGroups.length
                ? t('wsPeople.invites.groups', { groups: join(inGroups.map((one) => one.name)) })
                : null,
              invite.is_external ? t('wsPeople.invites.external') : null,
            ]
              .filter(Boolean)
              .join(' ')}
          </p>
          {guest || !levels.length ? null : (
            <p className="text-sm text-fg-muted">
              {t(runs ? 'wsPeople.limit.inside' : 'wsPeople.limit.insideThose', {
                sentence: limit(invite.clearance_rank, levels, 'will'),
              })}
            </p>
          )}
          <p className="text-sm text-fg-muted">
            {invite.invited_by_name
              ? t('wsPeople.invites.sentBy', { name: invite.invited_by_name, date })
              : t('wsPeople.invites.sentOn', { date })}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" className={touch} onClick={onRenew}>
            {t('wsPeople.invites.newLink')}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className={cn('text-danger-text', touch)}
            onClick={onWithdraw}
          >
            {t('wsPeople.invites.withdraw')}
          </Button>
        </div>
      </div>
    </Thing>
  )
}

// What a member's id can never be.
const LEAVE = 'leave'

function Withdraw({ invite, onClose }: { invite: Invite | null; onClose: () => void }) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const { setOpen } = usePageState()
  // Whom a row is assigned to may open it, also where who looks after the people does not.
  const passes = isAdminRole(workspace.role)
  const members = useMembers(workspace.id, invite !== null).data ?? []
  const [choice, setChoice] = useState('')
  const path = { workspace_id: workspace.id, invite_id: invite?.id ?? '' }
  const assigned = useQuery({
    queryKey: [...peopleKeys.invites(workspace.id), invite?.id, 'assignments'],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/invites/{invite_id}/assignments', {
          params: { path },
          signal,
        }),
      ),
    enabled: invite !== null,
    // Rows are given and taken all the time: what is asked is about those of now.
    staleTime: 0,
    gcTime: 0,
  })
  const count = assigned.data?.count
  const withdraw = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/invites/{invite_id}', {
          params: {
            path,
            query: !choice
              ? {}
              : choice === LEAVE
                ? { assignments: 'clear' }
                : { reassign_to: choice },
          },
        }),
      ),
    // Something was assigned to them meanwhile: ask.
    onError: () => void assigned.refetch(),
    onSuccess: async () => {
      setOpen(null)
      setChoice('')
      onClose()
      notify({ title: t('wsPeople.invites.withdrawn') })
      await queryClient.invalidateQueries({ queryKey: peopleKeys.invites(workspace.id) })
    },
  })
  return (
    <Ask
      open={invite !== null}
      onOpenChange={(open) => {
        if (open) return
        withdraw.reset()
        setChoice('')
        onClose()
      }}
      title={t('wsPeople.invites.question')}
      confirmLabel={t('wsPeople.invites.confirm')}
      destructive
      pending={withdraw.isPending}
      disabled={count === undefined || (count > 0 && !choice)}
      error={
        // Refused because something was assigned meanwhile: what to do with it is asked now.
        withdraw.isError && !(isApiError(withdraw.error, 409) && count)
          ? withdraw.error
          : assigned.isError
            ? assigned.error
            : undefined
      }
      onConfirm={() => invite && withdraw.mutate()}
    >
      <p>{t('wsPeople.invites.questionBody', { email: invite?.email ?? '' })}</p>
      {count ? (
        <>
          <FormField label={t('wsPeople.invites.assigned', { count })}>
            <Select value={choice} onChange={(event) => setChoice(event.target.value)}>
              <option value="" disabled>
                {t('wsPeople.invites.choose')}
              </option>
              <option value={LEAVE}>{t('wsPeople.invites.leave')}</option>
              {passes ? (
                <optgroup label={t('wsPeople.invites.pass')}>
                  {members
                    .filter(
                      (member) =>
                        member.status === 'active' &&
                        member.account_active &&
                        member.role !== 'guest',
                    )
                    .map((member) => (
                      <option key={member.user_id} value={member.user_id}>
                        {memberLabel(member, members)}
                      </option>
                    ))}
                </optgroup>
              ) : null}
            </Select>
          </FormField>
          <p>{t('wsPeople.invites.everywhere')}</p>
          {passes ? null : <p>{t('wsPeople.invites.passAdmin')}</p>}
        </>
      ) : count === 0 ? (
        <p>{t('wsPeople.invites.unassigned')}</p>
      ) : null}
    </Ask>
  )
}
