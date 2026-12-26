import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ChevronRight,
  Eye,
  EyeOff,
  Send,
  ShieldCheck,
  TriangleAlert,
  UsersRound,
} from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects } from '@/api/hooks'
import type { Level, Role, Workspace } from '@/api/hooks'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { ServiceNotice } from '@/features/notices/ServiceNotice'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { peopleKeys, useMembers } from './api'
import { useGroups } from './groups'
import type { PeopleGroup } from './groups'
import { LimitChoice, LimitClash } from './LimitFields'
import { grantsOf, isOpen, NEW_REACH, seenBy } from './reach'
import type { Reach, ReachProject } from './reach'
import { ReachFields } from './ReachFields'
import { grantableRoles, MAX_BULK_INVITES, nameInAddress, parseEmails } from './rules'
import { Segments } from './Segments'
import { useReachProjects, useReachWords } from './words'

type InviteRole = Exclude<Role, 'owner' | 'guest'>
const ROLES: InviteRole[] = ['viewer', 'editor', 'admin']
type Created = Schemas['InviteBulkResult']['invites'][number]

/** On a phone the dialog rises from the bottom. */
const sheet =
  'max-[760px]:top-auto max-[760px]:bottom-0 max-[760px]:left-0 max-[760px]:w-full max-[760px]:max-w-none max-[760px]:translate-x-0 max-[760px]:translate-y-0 max-[760px]:rounded-b-none max-[760px]:max-h-[calc(100dvh-1.5rem)]'

interface InviteDialogProps {
  workspace: Workspace
  workspaceLabel: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

/** Invites people: what they will do, which projects they will see, and the answer in words. */
export function InviteDialog({ workspace, workspaceLabel, open, onOpenChange }: InviteDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={cn('flex max-h-[calc(100dvh-2rem)] w-130 flex-col', sheet)}>
        {open ? (
          <InviteForm
            workspace={workspace}
            workspaceLabel={workspaceLabel}
            onClose={() => onOpenChange(false)}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

function daysOf(invite: Created): number {
  const time = Date.parse(invite.expires_at) - Date.parse(invite.created_at)
  return Math.max(1, Math.round(time / 86_400_000))
}

function InviteForm({
  workspace,
  workspaceLabel,
  onClose,
}: {
  workspace: Workspace
  workspaceLabel: string
  onClose: () => void
}) {
  const { t } = useTranslation('settings')
  const queryClient = useQueryClient()
  const notify = useToast()
  const { join, limit } = useReachWords()
  const levels = useLevels(workspace.id)
  const projects = useReachProjects(workspace.id)
  const general = useProjects(workspace.id).data?.find((project) => project.is_default)
  const members = useMembers(workspace.id).data
  // The others open more than this person may give.
  const groups = (useGroups(workspace.id).data ?? []).filter((group) => group.adds)
  const [emails, setEmails] = useState('')
  const [left, setLeft] = useState(false)
  const [role, setRole] = useState<InviteRole>(workspace.role === 'viewer' ? 'viewer' : 'editor')
  const [reach, setReach] = useState<Reach>(NEW_REACH)
  const [groupIds, setGroupIds] = useState<string[]>([])
  const [isExternal, setExternal] = useState(false)
  const [chosenRank, setRank] = useState<number | null>(null)
  const [advanced, setAdvanced] = useState(false)
  const [told, setTold] = useState(false)
  const field = useRef<HTMLInputElement>(null)
  const choice = useRef<HTMLDivElement>(null)
  const advancedId = useId()

  const mine = workspace.clearance_rank
  const allowed = (levels.data ?? []).filter((level) => level.rank <= mine)
  const usual =
    allowed.find((level) => level.rank === general?.default_level_rank)?.rank ??
    allowed[0]?.rank ??
    null
  const rank = chosenRank ?? usual

  const { valid, invalid } = parseEmails(emails)
  const here = (members ?? []).filter((member) => valid.includes(member.email.toLowerCase()))
  const invited = valid.filter((email) => !here.some((one) => one.email.toLowerCase() === email))
  const names = join(here.map((member) => member.name))

  const wrong = invalid.length
    ? t('wsPeople.invite.emailWrong', { word: shorten(invalid[0]!) })
    : invited.length > MAX_BULK_INVITES
      ? t('wsPeople.invite.tooMany', { count: MAX_BULK_INVITES })
      : here.length && !invited.length
        ? t('wsPeople.invite.allHere', { count: here.length, names, workspace: workspaceLabel })
        : null
  const emailStop = wrong ?? (invited.length ? null : t('wsPeople.invite.emailRequired'))
  const emailError = told ? emailStop : left ? wrong : null
  const limited = role !== 'admin' && !reach.all
  // Only who is limited to some projects can be external.
  const external = isExternal && limited
  // Nor do they administer: neither here nor by a group.
  const offered = external
    ? groups.filter((group) => !group.projects?.some((one) => one.role === 'admin'))
    : groups
  const inGroups = offered.filter((group) => groupIds.includes(group.id))
  // With groups the server says what comes of it all: it is what works it out on acceptance.
  const asked: Schemas['InviteReach'] = {
    role,
    clearance_rank: rank ?? 0,
    all_projects: reach.all,
    projects: grantsOf(reach),
    group_ids: inGroups.map((group) => group.id),
    is_external: external,
  }
  const given = useQuery({
    queryKey: [...peopleKeys.invites(workspace.id), 'preview', asked],
    queryFn: () =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/invites/preview', {
          params: { path: { workspace_id: workspace.id } },
          body: asked,
        }),
      ),
    enabled: role !== 'admin' && rank !== null && inGroups.length > 0,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  })
  const nothing =
    limited &&
    !reach.only.length &&
    !given.data?.hidden_projects &&
    !(given.data?.projects ?? inGroups.flatMap((group) => group.projects ?? [])).length

  const create = useMutation({
    mutationFn: (body: Schemas['InviteBulkCreate']) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/invites/bulk', {
          params: { path: { workspace_id: workspace.id } },
          body,
        }),
      ),
    onSuccess: ({ invites }) => {
      void queryClient.invalidateQueries({ queryKey: peopleKeys.invites(workspace.id) })
      // Without e-mail the links are the only way in: they stay on screen until copied.
      if (!invites.length || invites.some((invite) => !invite.emailed)) return
      onClose()
      notify({
        title:
          invites.length > 1
            ? t('wsPeople.invite.sentMany', { count: invites.length })
            : t('wsPeople.invite.sent', { email: invites[0]!.email }),
        action: {
          label: t('wsPeople.invite.copy', { count: invites.length }),
          onClick: () => void copy(invites),
        },
      })
    },
  })

  async function copy(invites: Created[]) {
    const many = invites.length > 1
    const text = many
      ? invites.map((invite) => `${invite.email} ${invite.link}`).join('\n')
      : invites[0]!.link
    try {
      await navigator.clipboard.writeText(text)
      notify({
        title: t(many ? 'wsPeople.invite.copiedMany' : 'wsPeople.invite.copied', {
          days: daysOf(invites[0]!),
        }),
      })
    } catch {
      notify({ tone: 'error', title: t('wsPeople.invite.copyFailed') })
    }
  }

  if (create.data?.invites.length) {
    return <Links invites={create.data.invites} skipped={create.data.skipped} />
  }
  // Everybody turned out to be here already: the list of people was older than the server's.
  const skipped = create.data?.skipped.map((item) => item.email) ?? []

  function submit(event: FormEvent) {
    event.preventDefault()
    setTold(true)
    if (emailStop) return field.current?.focus()
    if (nothing) {
      const list = choice.current
      const target =
        list?.querySelector<HTMLElement>('[role=checkbox]') ??
        list?.querySelector<HTMLElement>('[role=radio]')
      return target?.focus()
    }
    if (rank === null || !projects.data) return
    create.mutate({
      emails: invited,
      role,
      clearance_rank: rank,
      all_projects: role === 'admin' || reach.all,
      projects: role === 'admin' ? [] : grantsOf(reach),
      group_ids: inGroups.map((group) => group.id),
      is_external: external,
    })
  }

  const who =
    invited.length > 1
      ? t('wsPeople.answer.many')
      : invited[0]
        ? (nameInAddress(invited[0]) ?? invited[0])
        : t('wsPeople.answer.nobody')
  const sentence = rank === null ? '' : limit(rank, levels.data ?? [], 'will')
  const failed = projects.isError ? projects : levels.isError ? levels : null

  return (
    <form onSubmit={submit} noValidate className="flex min-h-0 flex-col">
      <DialogHeader title={t('wsPeople.invite.title', { workspace: workspaceLabel })} />
      <DialogBody className="grid min-h-0 content-start gap-5 space-y-0 overflow-y-auto text-fg">
        <ServiceNotice kind="email.invite" workspace={workspace} />
        {create.isError ? <FormAlert>{errorMessage(create.error)}</FormAlert> : null}
        {skipped.length ? (
          <FormAlert>
            {t('wsPeople.invite.allHere', {
              count: skipped.length,
              names: join(skipped),
              workspace: workspaceLabel,
            })}
          </FormAlert>
        ) : null}
        <FormField
          label={t('wsPeople.invite.email')}
          error={emailError ? <span role="alert">{emailError}</span> : undefined}
          help={
            here.length && invited.length
              ? t('wsPeople.invite.someHere', { count: here.length, names })
              : t('wsPeople.invite.emailHelp')
          }
        >
          <Input
            ref={field}
            autoFocus
            inputMode="email"
            autoCapitalize="none"
            autoComplete="off"
            spellCheck={false}
            placeholder={t('wsPeople.invite.placeholder')}
            value={emails}
            onChange={(event) => {
              setEmails(event.target.value)
              setLeft(false)
            }}
            // A single line would glue pasted lines together: they become separate addresses.
            onPaste={(event) => {
              const text = event.clipboardData.getData('text')
              if (!/[\r\n]/.test(text)) return
              event.preventDefault()
              const { selectionStart, selectionEnd } = event.currentTarget
              const lines = text
                .trim()
                .split(/\s*[\r\n]+\s*/)
                .join(', ')
              setEmails(
                emails.slice(0, selectionStart ?? emails.length) +
                  lines +
                  emails.slice(selectionEnd ?? emails.length),
              )
            }}
            onBlur={() => setLeft(true)}
            className="max-[760px]:h-11"
          />
        </FormField>
        <div className="grid gap-1.5">
          <p className="text-sm font-semibold">{t('wsPeople.invite.role')}</p>
          <Segments<InviteRole>
            label={t('wsPeople.invite.role')}
            value={role}
            onChoose={setRole}
            options={ROLES.filter((value) =>
              grantableRoles(workspace.role, undefined, external).includes(value),
            ).map((value) => ({
              value,
              label: t(`wsPeople.can.${value}`),
            }))}
          />
          <p className="text-sm text-fg-muted">{t(`wsPeople.help.${role}`)}</p>
        </div>
        <div ref={choice} className="grid gap-1">
          <p className="text-sm font-semibold">{t('wsPeople.projects.title.will')}</p>
          {failed ? (
            <LoadError error={failed.error} onRetry={failed.refetch} className="p-0 sm:p-0" />
          ) : !projects.data ? (
            <ListLoading rows={2} />
          ) : role === 'admin' ? (
            <p className="text-md">
              {t('wsPeople.projects.manages')}{' '}
              <span className="text-fg-muted">{t('wsPeople.projects.managesWhy')}</span>
            </p>
          ) : (
            <ReachFields
              label={t('wsPeople.projects.title.will')}
              voice="will"
              value={reach}
              before={NEW_REACH}
              projects={projects.data}
              onChange={setReach}
            />
          )}
          {limited ? (
            <div className="mt-1 grid gap-1">
              <Checkbox
                checked={isExternal}
                onCheckedChange={(on) => setExternal(on === true)}
                label={t('wsPeople.external.label')}
                className="min-h-8.5 justify-self-start max-[760px]:min-h-11"
              />
              {external ? (
                <p className="text-sm text-pretty text-fg-muted">{t('wsPeople.external.invite')}</p>
              ) : null}
            </div>
          ) : null}
        </div>
        {offered.length ? (
          <div className="grid gap-1">
            <p className="text-sm font-semibold">{t('wsPeople.groups.invite')}</p>
            <div className="grid gap-x-5 sm:grid-cols-2">
              {offered.map((group) => (
                <Checkbox
                  key={group.id}
                  checked={groupIds.includes(group.id)}
                  onCheckedChange={(on) =>
                    setGroupIds(
                      on === true
                        ? [...groupIds, group.id]
                        : groupIds.filter((id) => id !== group.id),
                    )
                  }
                  label={<span className="min-w-0 truncate">{group.name}</span>}
                  className="flex min-h-8.5 min-w-0 max-[760px]:min-h-11"
                />
              ))}
            </div>
            {inGroups.length ? (
              <p className="text-sm text-fg-muted">{t('wsPeople.groups.inviteHint')}</p>
            ) : null}
          </div>
        ) : null}
        {rank !== null && levels.data ? (
          <div>
            <button
              type="button"
              aria-expanded={advanced}
              aria-controls={advanced ? advancedId : undefined}
              onClick={() => setAdvanced(!advanced)}
              className="flex min-h-9 w-full cursor-pointer items-start gap-2 rounded-sm py-1.5 text-left text-sm outline-none focus-visible:shadow-focus max-[760px]:min-h-11"
            >
              <ChevronRight
                aria-hidden
                className={cn(
                  'mt-0.5 size-3.5 shrink-0 text-fg-subtle transition-[rotate] duration-(--duration-base)',
                  advanced && 'rotate-90',
                )}
              />
              <span className="font-semibold">{t('wsPeople.invite.advanced')}</span>
              {advanced ? null : (
                <span className="text-pretty text-fg-muted">
                  {t('wsPeople.limit.closed', { sentence })}
                  {rank === usual ? ` ${t('wsPeople.limit.usual')}` : null}
                </span>
              )}
            </button>
            {advanced ? (
              <div id={advancedId} className="grid gap-1.5 pt-1 pl-5.5 anim-fade">
                <p className="text-sm font-semibold">{t('wsPeople.limit.title')}</p>
                <LimitChoice levels={levels.data} value={rank} mine={mine} onChoose={setRank}>
                  {t('wsPeople.limit.help', { sentence })}
                  {rank === usual ? ` ${t('wsPeople.limit.usual')}` : null}
                </LimitChoice>
              </div>
            ) : null}
          </div>
        ) : null}
      </DialogBody>
      {rank !== null && projects.data && levels.data ? (
        <Answer
          who={who}
          role={role}
          reach={reach}
          groups={inGroups}
          given={given.data}
          failed={given.error}
          external={external}
          rank={rank}
          usual={rank === usual}
          mine={mine}
          levels={levels.data}
          projects={projects.data}
          stop={told && nothing}
          onRaise={setRank}
        />
      ) : null}
      <DialogFooter>
        <DialogClose asChild>
          <Button variant="ghost" className="max-[760px]:h-11">
            {t('page.cancel')}
          </Button>
        </DialogClose>
        <Button
          type="submit"
          variant="primary"
          loading={create.isPending}
          className="max-[760px]:h-11"
        >
          <Send aria-hidden />
          {t('wsPeople.invite.send', { count: Math.max(1, invited.length) })}
        </Button>
      </DialogFooter>
    </form>
  )
}

const shorten = (word: string) => (word.length > 26 ? `${word.slice(0, 25)}…` : word)

/** What will open, by name, and what stays hidden: always in sight, it follows every choice. */
function Answer({
  who,
  role,
  reach,
  groups,
  given,
  failed,
  external,
  rank: chosenRank,
  usual,
  mine,
  levels,
  projects,
  stop,
  onRaise,
}: {
  who: string
  role: InviteRole
  reach: Reach
  /** The groups they are put in. */
  groups: PeopleGroup[]
  /** With groups: what they will have, as the server works it out. */
  given: Schemas['InviteReachOut'] | undefined
  failed: unknown
  external: boolean
  rank: number
  usual: boolean
  mine: number
  levels: Level[]
  projects: ReachProject[]
  /** They pressed "Send" without any project. */
  stop: boolean
  onRaise: (rank: number) => void
}) {
  const { t, i18n } = useTranslation('settings')
  const { naming, join, limit } = useReachWords()
  const admin = role === 'admin'
  const byGroups = !admin && groups.length > 0
  const able = t(`wsPeople.able.${((byGroups && given?.role) || role) as InviteRole}`)
  const rank = Math.max(chosenRank, (byGroups && given?.clearance_rank) || 0)
  const roles = new Map(given?.projects.map((one) => [one.project_id, one.role]))
  const seen = admin
    ? projects
    : byGroups
      ? projects.filter((project) => (reach.all && isOpen(project)) || roles.has(project.id))
      : seenBy(reach, projects)
  // A group may give another role in some projects than in the workspace.
  const apart = byGroups
    ? ROLES.map((one) => ({ one, in: seen.filter((project) => roles.get(project.id) === one) }))
        .filter((entry) => entry.in.length)
        .map((entry) =>
          t('wsPeople.answer.apart', {
            projects: naming(entry.in, 5),
            able: t(`wsPeople.able.${entry.one}`),
          }),
        )
        .join(' ')
    : null
  const full = byGroups
    ? groups.filter((group) => given?.full_group_ids.includes(group.id)).map((one) => one.name)
    : []
  // What the groups open and the person inviting does not is told as a number.
  const more =
    byGroups && given?.hidden_projects
      ? t('wsPeople.groups.unknown', { count: given.hidden_projects })
      : null
  const hidden = projects.filter((project) => !seen.includes(project))
  const extra = seen.filter((project) => !isOpen(project))
  const open = projects.filter(isOpen)

  let text: string
  if (admin) text = t('wsPeople.answer.manages', { who })
  else if (byGroups && !given) text = failed ? errorMessage(failed) : t('wsPeople.groups.check')
  else if (!seen.length) text = more ? '' : t('wsPeople.answer.none', { who })
  else if (!reach.all || !open.length) {
    text =
      seen.length > 4
        ? t('wsPeople.answer.onlyMany', {
            who,
            count: seen.length,
            projects: naming(seen, 5),
            able,
          })
        : t('wsPeople.answer.only', { who, projects: naming(seen, 5), able })
  } else {
    const every =
      open.length === 1
        ? open[0]!.name
        : t(openKey(open.length, i18n.language), { count: open.length })
    text = extra.length
      ? t('wsPeople.answer.allPlus', { who, open: every, private: naming(extra), able })
      : t('wsPeople.answer.all', { who, open: every, able })
  }
  const [first, second] = hidden
  const without =
    !seen.length || !first || (byGroups && !given)
      ? null
      : hidden.length > 2
        ? t('wsPeople.answer.hiddenMany', { count: hidden.length })
        : second
          ? t('wsPeople.answer.hiddenTwo', { first: first.name, second: second.name })
          : t('wsPeople.answer.hidden', { project: first.name })
  const inside =
    usual && rank === chosenRank
      ? null
      : t(admin ? 'wsPeople.limit.inside' : 'wsPeople.limit.insideThose', {
          sentence: limit(rank, levels, 'will'),
        })
  // An open project is read by everybody: there they learn every name.
  const names = !external
    ? null
    : seen.some(isOpen)
      ? `${t('wsPeople.external.answer')} ${t('wsPeople.external.open')}`
      : t('wsPeople.external.answer')
  const left = full.length ? t('wsPeople.answer.full', { groups: join(full) }) : null
  const spoken = useSettled(
    [text, apart, more, left, without, inside, names].filter(Boolean).join(' '),
  )

  return (
    <div
      role="group"
      aria-label={t('wsPeople.answer.title')}
      className="grid max-h-[38dvh] shrink-0 gap-1.5 overflow-y-auto bg-secondary-soft px-5 py-3 text-sm"
    >
      <Told icon={<Eye />}>{[text, apart, more].filter(Boolean).join(' ')}</Told>
      {left ? (
        <Told icon={<TriangleAlert />} className="text-warning-text">
          {left}
        </Told>
      ) : null}
      {stop ? (
        <Told icon={<TriangleAlert />} className="text-danger-text">
          <span role="alert">{t('wsPeople.projects.pick')}</span>
        </Told>
      ) : null}
      {without ? (
        <Told icon={<EyeOff />} className="text-fg-muted">
          {without}
        </Told>
      ) : null}
      {inside ? (
        <Told icon={<ShieldCheck />} className="text-fg-muted">
          {inside}
        </Told>
      ) : null}
      {names ? (
        <Told icon={<UsersRound />} className="text-fg-muted">
          {names}
        </Told>
      ) : null}
      {!admin && seen.some((project) => project.default_level_rank > rank) ? (
        <Told icon={<TriangleAlert />} className="text-warning-text">
          <LimitClash
            projects={seen}
            levels={levels}
            rank={rank}
            mine={mine}
            voice="will"
            onRaise={onRaise}
          />
        </Told>
      ) : null}
      <span role="status" className="sr-only">
        {spoken}
      </span>
    </div>
  )
}

/** Italian says "gli 8", "gli 11", "gli 80": the numbers that start with a vowel. */
function openKey(count: number, language: string) {
  const vowel = count === 11 || /^8/.test(String(count))
  return language.startsWith('it') && vowel ? 'wsPeople.answer.openGli' : 'wsPeople.answer.open'
}

function Told({
  icon,
  className,
  children,
}: {
  icon: ReactNode
  className?: string
  children: ReactNode
}) {
  return (
    <p className={cn('flex gap-2.5 text-pretty', className)}>
      <span aria-hidden className="mt-0.5 shrink-0 text-fg-muted [&>svg]:size-4">
        {icon}
      </span>
      <span className="min-w-0 wrap-anywhere">{children}</span>
    </p>
  )
}

/** The text once it stopped changing, so that a screen reader is not interrupted at every key. */
function useSettled(text: string): string {
  const [settled, setSettled] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(text), 1200)
    return () => window.clearTimeout(timer)
  }, [text])
  return settled
}

/** The links, shown once, when the server does not send them by e-mail. */
function Links({ invites, skipped }: Schemas['InviteBulkResult']) {
  const { t } = useTranslation('settings')
  const { join } = useReachWords()
  const count = invites.length
  return (
    <>
      <DialogHeader title={t('wsPeople.invite.ready', { count })} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        <DialogDescription>
          {t('wsPeople.invite.byHand', { count, days: daysOf(invites[0]!) })}
        </DialogDescription>
        {invites.map((invite) => (
          <div key={invite.id} className="grid gap-1">
            <p className="text-sm font-semibold wrap-anywhere text-fg">{invite.email}</p>
            <CopyField
              value={invite.link}
              label={t('wsPeople.invite.linkFor', { email: invite.email })}
            />
          </div>
        ))}
        {skipped.length ? (
          <p className="text-sm">
            {t('wsPeople.invite.someHere', {
              count: skipped.length,
              names: join(skipped.map((item) => item.email)),
            })}
          </p>
        ) : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button variant="primary" className="max-[760px]:h-11">
            {t('page.done')}
          </Button>
        </DialogClose>
      </DialogFooter>
    </>
  )
}
