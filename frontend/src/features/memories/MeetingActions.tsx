import { Check, Link2, Lock, Plus, Shield } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { Input, Select } from '@/components/ui/Input'
import { pagePaths } from '@/features/pages/paths'
import { useMembers } from '@/features/people/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useApproveAction } from './actionItems'
import type { ActionProposal, MeetingActions as Proposals } from './actionItems'

/** The longest title of a row. */
const TITLE_MAX = 255

/**
 * The action items of a meeting. They are proposals: each one waits until a person
 * who can edit a tracker approves it, and that person's approval creates the row.
 */
export function MeetingActions({
  itemId,
  levelRank,
  proposals,
}: {
  itemId: string
  levelRank: number
  proposals: Proposals
}) {
  const { t } = useTranslation('memories')
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id).data
  const [creating, setCreating] = useState<ActionProposal | null>(null)
  const canCreate = proposals.targets.length > 0

  return (
    <section aria-labelledby="meeting-actions" className="mt-5">
      <h3
        id="meeting-actions"
        className="font-display text-lg font-semibold tracking-heading text-fg"
      >
        {t('actions.title')}
      </h3>
      <ul className="mt-2 border-t border-border">
        {proposals.items.map((item) => {
          const project = projects?.find((entry) => entry.id === item.row?.project_id)
          // An action with its row in a tracker is taken care of, as if it were ticked.
          const done = item.done || item.row != null || item.created
          return (
            <li
              key={item.id}
              className="flex items-center gap-3 border-b border-border py-2.5 text-sm"
            >
              <span
                role="img"
                aria-label={t(
                  item.done ? 'actions.done' : done ? 'actions.created' : 'actions.open',
                )}
                className={cn(
                  'grid size-4 shrink-0 place-items-center rounded-xs border',
                  done
                    ? 'border-secondary bg-secondary text-on-secondary'
                    : 'border-border-control',
                )}
              >
                {done ? <Check aria-hidden className="size-3 stroke-[2.4]" /> : null}
              </span>
              <span className="min-w-0 flex-1">
                <span
                  className={cn('block font-medium break-words text-fg', done && 'text-fg-muted')}
                >
                  {item.text}
                </span>
                {item.owner_name ? (
                  <span className="block text-xs text-fg-subtle">
                    {item.owner_name}
                    {item.user_id
                      ? null
                      : ` · ${t(item.owner_ambiguous ? 'actions.ambiguous' : 'actions.notMember')}`}
                  </span>
                ) : null}
              </span>
              {item.row ? (
                <Link
                  to={pagePaths.page(workspace.slug, project?.slug ?? '-', item.row.id)}
                  title={item.row.title}
                  className={cn(
                    'inline-flex max-w-2/5 min-w-0 items-center gap-1.5 rounded-xs text-xs font-semibold text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none',
                    item.row.key && 'shrink-0 font-mono',
                  )}
                >
                  <Link2 aria-hidden className={cn(iconSm, 'shrink-0')} />
                  <span className="truncate">{item.row.key ?? item.row.title}</span>
                </Link>
              ) : item.created ? (
                <span className="shrink-0 text-xs text-fg-subtle">{t('actions.created')}</span>
              ) : canCreate && !done ? (
                <Button size="sm" className="shrink-0" onClick={() => setCreating(item)}>
                  <Plus aria-hidden />
                  {t('actions.create')}
                </Button>
              ) : null}
            </li>
          )
        })}
      </ul>
      <Dialog open={creating !== null} onOpenChange={(open) => !open && setCreating(null)}>
        <DialogContent className="w-150">
          {creating ? (
            canCreate ? (
              <CreateIssue
                itemId={itemId}
                levelRank={levelRank}
                proposal={creating}
                proposals={proposals}
                onDone={() => setCreating(null)}
              />
            ) : (
              <NoTracker />
            )
          ) : null}
        </DialogContent>
      </Dialog>
    </section>
  )
}

/** What the dialog shows when the list of trackers became empty while it was open. */
function NoTracker() {
  const { t } = useTranslation('memories')
  const { t: tCommon } = useTranslation()
  return (
    <>
      <DialogHeader title={t('actions.noTrackerTitle')} closable={false} />
      <DialogBody>
        <p className="flex items-start gap-2 text-sm">
          <Lock aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
          <span>{t('actions.noTracker')}</span>
        </p>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{tCommon('ui.close')}</Button>
        </DialogClose>
      </DialogFooter>
    </>
  )
}

function CreateIssue({
  itemId,
  levelRank,
  proposal,
  proposals,
  onDone,
}: {
  itemId: string
  levelRank: number
  proposal: ActionProposal
  proposals: Proposals
  onDone: () => void
}) {
  const { t } = useTranslation('memories')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const projects = useProjects(workspace.id).data
  const level = useLevels(workspace.id).data?.find((entry) => entry.rank === levelRank)
  const members = useMembers(workspace.id).data?.filter((member) => member.status === 'active')
  const approve = useApproveAction(itemId)

  const [databaseId, setDatabaseId] = useState(proposals.targets[0]!.id)
  const [title, setTitle] = useState(proposal.text.slice(0, TITLE_MAX))
  const [assignee, setAssignee] = useState(proposal.user_id ?? '')
  const [due, setDue] = useState('')
  const [type, setType] = useState<string | undefined>(undefined)
  // The tracker may leave the list while the form is open: nothing is created until the
  // person chooses another.
  const target = proposals.targets.find((entry) => entry.id === databaseId)
  const chosenType = type ?? target?.type_options[0]?.id

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!target) return
    const values: Record<string, unknown> = {}
    if (assignee && target.assignee_property_id) values[target.assignee_property_id] = [assignee]
    if (due && target.due_property_id) values[target.due_property_id] = due
    if (chosenType && target.type_property_id) values[target.type_property_id] = chosenType
    approve.mutate(
      { databaseId: target.id, id: proposal.id, title: title.trim(), values },
      {
        onSuccess: ({ rows }) => {
          notify({ title: t('actions.createdToast', { name: rows[0]?.key ?? rows[0]?.title }) })
          onDone()
        },
      },
    )
  }

  return (
    <form onSubmit={submit} noValidate>
      <DialogHeader title={t('actions.dialogTitle')} />
      <DialogBody className="space-y-4">
        {approve.isError ? <FormAlert>{errorMessage(approve.error)}</FormAlert> : null}
        <FormField
          label={t('actions.tracker')}
          error={target ? undefined : t('actions.trackerGone')}
        >
          <Select
            value={target?.id ?? ''}
            onChange={(event) => {
              setDatabaseId(event.target.value)
              setType(undefined)
            }}
          >
            {target ? null : <option value="" />}
            {proposals.targets.map((entry) => {
              const project = projects?.find((candidate) => candidate.id === entry.project_id)
              return (
                <option key={entry.id} value={entry.id}>
                  {project ? `${entry.title} · ${project.name}` : entry.title}
                </option>
              )
            })}
          </Select>
        </FormField>
        <FormField label={t('actions.titleLabel')}>
          <Input
            value={title}
            maxLength={TITLE_MAX}
            onChange={(event) => setTitle(event.target.value)}
          />
        </FormField>
        <div className="grid gap-4 sm:grid-cols-3">
          <FormField
            label={t('actions.assignee')}
            help={
              proposal.owner_name && !proposal.user_id
                ? t(proposal.owner_ambiguous ? 'actions.ambiguousHelp' : 'actions.unmatched', {
                    name: proposal.owner_name,
                  })
                : undefined
            }
          >
            <Select value={assignee} onChange={(event) => setAssignee(event.target.value)}>
              <option value="">{t('actions.unassigned')}</option>
              {(members ?? []).map((member) => (
                <option key={member.user_id} value={member.user_id}>
                  {member.name}
                </option>
              ))}
            </Select>
          </FormField>
          {target?.due_property_id ? (
            <FormField label={t('actions.due')}>
              <Input type="date" value={due} onChange={(event) => setDue(event.target.value)} />
            </FormField>
          ) : null}
          {target?.type_property_id ? (
            <FormField label={t('actions.type')}>
              <Select value={chosenType ?? ''} onChange={(event) => setType(event.target.value)}>
                {target.type_options.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.name}
                  </option>
                ))}
              </Select>
            </FormField>
          ) : null}
        </div>
        <p className="flex items-center gap-2 text-xs text-fg-muted">
          <Shield aria-hidden className={iconSm} />
          <span>{t('actions.visibility', { level: level ? levelName(level, tCommon) : '' })}</span>
        </p>
      </DialogBody>
      <DialogFooter className="items-center">
        <DialogClose asChild>
          <Button>{tCommon('ui.cancel')}</Button>
        </DialogClose>
        <Button
          type="submit"
          variant="primary"
          loading={approve.isPending}
          disabled={!title.trim() || !target}
        >
          <Plus aria-hidden />
          {t('actions.create')}
        </Button>
      </DialogFooter>
    </form>
  )
}
