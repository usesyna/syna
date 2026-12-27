import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { errorKey, errorMessage } from '@/api/errors'
import { isApiError } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useLevels } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { useMembers } from '@/features/people/api'
import { useChangeWords } from '@/features/people/groups'
import { Until } from '@/features/people/Until'
import { Choices } from '@/features/settings/lines/controls'
import type { Option } from '@/features/settings/lines/controls'
import { useToast } from '@/lib/toast'
import { useAccessRequest, useAnswer } from './api'
import type { AccessRequest } from './api'

/** A request for access and what to answer. */
export function RequestCard({ id, workspace }: { id: string; workspace: Workspace }) {
  const { t } = useTranslation('accessRequests')
  const request = useAccessRequest(id)
  if (request.isPending) return <ListLoading rows={2} />
  if (isApiError(request.error, 404)) return <p className="text-fg-muted">{t('closed')}</p>
  if (request.isError)
    return <LoadError error={request.error} onRetry={() => void request.refetch()} />
  return <Open key={id} request={request.data} workspace={workspace} />
}

const GROUP = 'group:'

function Open({ request, workspace }: { request: AccessRequest; workspace: Workspace }) {
  const { t } = useTranslation('accessRequests')
  const notify = useToast()
  const queryClient = useQueryClient()
  const levels = useLevels(workspace.id)
  const members = useMembers(workspace.id)
  const answer = useAnswer(request.id)
  const words = useChangeWords(
    (userId) =>
      userId === request.person.user_id
        ? request.person.name
        : members.data?.find((person) => person.user_id === userId)?.name,
    levels.data ?? [],
  )
  const [picked, setPicked] = useState<string | null>(request.blocked ? null : 'read')
  const [endsOn, setEndsOn] = useState<string | null>(null)
  const [change, setChange] = useState<Schemas['GroupChange'] | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const [failure, setFailure] = useState<unknown>()

  const { person, title, blocked } = request
  const name = person.name
  const level = levels.data?.find((item) => item.rank === request.level_rank)
  const group = picked?.startsWith(GROUP) ? picked.slice(GROUP.length) : null
  const effects = change ? words(change) : null

  if (done) return <p role="status">{done}</p>

  async function give(body: Parameters<typeof answer.mutateAsync>[0], said: string) {
    setFailure(undefined)
    try {
      await answer.mutateAsync(body)
      setDone(said)
      notify({ title: said })
    } catch (error) {
      if (isApiError(error) && error.code === 'group.confirmation_required') {
        setChange(error.params.change as Schemas['GroupChange'])
        return
      }
      setChange(null)
      setFailure(error)
      const changed = isApiError(error) && error.code === 'access_request.changed'
      // What it gives now is chosen after seeing it.
      if (changed) setPicked(null)
      if (changed || isApiError(error, 404) || errorKey(error) === 'groupChanged')
        void queryClient.invalidateQueries({ queryKey: ['access-requests', request.id] })
    }
  }

  const options: Option<string>[] = [
    ...(blocked
      ? []
      : [
          {
            value: 'read',
            label: t('read'),
            hint:
              [
                request.whole_project && t('wholeProject', { project: request.project_name }),
                request.raises_clearance && t('raises', { name }),
              ]
                .filter(Boolean)
                .join(' ') || undefined,
          },
        ]),
    ...request.groups.map((item) => ({
      value: GROUP + item.id,
      label: t('group', { group: item.name }),
      hint: t('groupHint'),
    })),
  ]

  return (
    <div className="grid gap-5">
      <div className="grid gap-3">
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <Avatar name={name} userId={person.user_id} size="sm" decorative />
          <b className="font-semibold">{name}</b>
          <span className="min-w-0 text-fg-muted wrap-anywhere">{person.email}</span>
          {person.is_guest || person.is_external ? (
            <span className="text-fg-muted">
              {t(person.is_guest ? 'personGuest' : 'personExternal')}
            </span>
          ) : null}
        </p>
        {request.note ? (
          <blockquote className="border-l-2 border-border pl-3 whitespace-pre-wrap wrap-anywhere">
            {request.note}
          </blockquote>
        ) : null}
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-fg-muted">
          <span className="wrap-anywhere">
            {request.kind === 'project'
              ? t('what.project', { title })
              : t(`what.${request.kind}`, {
                  title: title || t('untitled'),
                  project: request.project_name,
                })}
          </span>
          {level && request.kind !== 'project' ? <LevelTag level={level} plain /> : null}
        </p>
      </div>

      {blocked ? (
        <p className="max-w-(--measure) text-sm text-fg-muted">
          {t(`blocked.${blocked}`, { name })}
        </p>
      ) : null}

      {options.length ? (
        <div className="grid gap-3">
          <Choices
            label={t('answer')}
            options={options}
            value={picked}
            disabled={answer.isPending}
            onChoose={(value) => {
              setPicked(value)
              setChange(null)
              setFailure(undefined)
            }}
          />
          {group || (picked === 'read' && request.can_end) ? (
            <div className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
              {t('until')}
              <Until
                value={endsOn}
                of={title || t('untitled')}
                zone={workspace.time_zone}
                disabled={answer.isPending}
                onChange={(value) => {
                  setEndsOn(value)
                  setChange(null)
                }}
              />
            </div>
          ) : null}
        </div>
      ) : null}

      {effects?.length ? (
        <div role="status" className="grid gap-1 text-sm">
          <p className="font-semibold">{t('effects')}</p>
          <ul className="list-disc space-y-1 pl-5">
            {effects.map(({ text }) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {failure ? <FormAlert>{errorMessage(failure)}</FormAlert> : null}

      <div className="flex flex-wrap gap-2">
        {options.length ? (
          <Button
            variant="primary"
            disabled={!picked}
            loading={answer.isPending}
            onClick={() =>
              void give(
                group
                  ? {
                      answer: 'group',
                      shown: request.shown,
                      group_id: group,
                      ends_on: endsOn,
                      confirm: change?.confirm ?? null,
                    }
                  : {
                      answer: 'read',
                      shown: request.shown,
                      ends_on: request.can_end ? endsOn : null,
                    },
                t('given', { name }),
              )
            }
          >
            {t(change ? 'confirm' : group ? 'add' : 'give')}
          </Button>
        ) : null}
        <Button
          disabled={answer.isPending}
          onClick={() => void give({ answer: 'no' }, t('declined'))}
        >
          {t('no')}
        </Button>
      </div>
      <p className="text-sm text-fg-muted">{t('noHint', { name })}</p>
    </div>
  )
}
