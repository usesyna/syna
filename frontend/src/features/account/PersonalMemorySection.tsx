import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
import type { components } from '@/api/schema'
import { errorMessage } from '@/api/errors'
import { useMe, useWorkspaces } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useToast } from '@/lib/toast'
import { AccountSection } from './Section'

type Entry = components['schemas']['PersonalMemoryOut']

const MAX_LENGTH = 500
type MemoryKey = readonly ['me', 'memory', string]
/** Per account: a tab signed in again as someone else never shows the previous one's. */
export const personalMemoryKey = (userId: string): MemoryKey => ['me', 'memory', userId]

/** A refusal of the server, in the person's language when it is one of ours. */
function useMemoryError() {
  const { t } = useTranslation('account')
  return (error: unknown) => {
    if (isApiError(error)) {
      if (error.code === 'memory.personal_full') return t('memory.full')
      if (error.code === 'memory.personal_unavailable') return t('memory.unavailable')
      if (error.code === 'memory.personal_invalid') return t('memory.invalid')
    }
    return errorMessage(error)
  }
}

/**
 * What Syna remembers about the person: what they told Ask about themselves, or wrote here.
 * Only they read it, and Ask uses it only for their own questions, in its workspace.
 */
export function PersonalMemorySection() {
  const { t } = useTranslation('account')
  const workspaces = useWorkspaces().filter((workspace) => workspace.role !== 'guest')
  const userId = useMe().data?.user.id
  const memoryKey = personalMemoryKey(userId ?? '')
  const entries = useQuery({
    queryKey: memoryKey,
    queryFn: () => unwrap(api.GET('/api/v1/me/memory')),
    enabled: Boolean(userId),
  })
  const many = workspaces.length > 1
  const groups = workspaces
    .map((workspace) => ({
      workspace,
      entries: (entries.data ?? []).filter((entry) => entry.workspace_id === workspace.id),
    }))
    .filter((group) => group.entries.length > 0)

  return (
    <AccountSection title={t('memory.title')} lead={t('memory.lead')}>
      <div className="grid max-w-120 gap-5">
        {entries.isPending ? (
          <Skeleton className="h-16 rounded-sm" />
        ) : entries.isError ? (
          <FormAlert>{errorMessage(entries.error)}</FormAlert>
        ) : groups.length === 0 ? (
          <p className="text-sm text-fg-subtle">{t('memory.empty')}</p>
        ) : (
          groups.map((group) => (
            <div key={group.workspace.id} className="grid gap-1.5">
              {many ? (
                <h3 className="text-xs font-semibold text-fg-subtle">{group.workspace.name}</h3>
              ) : null}
              <ul className="divide-y divide-border rounded-sm shadow-[inset_0_0_0_1px_var(--color-border)]">
                {group.entries.map((entry) => (
                  <EntryRow key={entry.id} entry={entry} memoryKey={memoryKey} />
                ))}
              </ul>
            </div>
          ))
        )}
        {workspaces.length > 0 && userId ? (
          <AddForm key={userId} workspaces={workspaces} many={many} userId={userId} />
        ) : null}
      </div>
    </AccountSection>
  )
}

function EntryRow({ entry, memoryKey }: { entry: Entry; memoryKey: MemoryKey }) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const describe = useMemoryError()
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(entry.text)
  const trimmed = text.trim()

  const save = useMutation({
    mutationFn: (value: string) =>
      unwrap(
        api.PATCH('/api/v1/me/memory/{item_id}', {
          params: { path: { item_id: entry.id } },
          body: { text: value },
        }),
      ),
    onSuccess: (saved) => {
      queryClient.setQueryData<Entry[]>(memoryKey, (all) =>
        all?.map((item) => (item.id === saved.id ? saved : item)),
      )
      setEditing(false)
    },
  })
  const forget = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/me/memory/{item_id}', { params: { path: { item_id: entry.id } } }),
      ),
    onSuccess: () => {
      queryClient.setQueryData<Entry[]>(memoryKey, (all) =>
        all?.filter((item) => item.id !== entry.id),
      )
      notify({ title: t('memory.forgotten') })
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    if (trimmed && trimmed !== entry.text) save.mutate(trimmed)
    else setEditing(false)
  }

  if (editing) {
    return (
      <li className="px-3 py-2.5">
        <form onSubmit={submit} noValidate className="grid gap-2">
          {save.isError ? <FormAlert>{describe(save.error)}</FormAlert> : null}
          <Input
            aria-label={t('memory.editLabel')}
            value={text}
            maxLength={MAX_LENGTH}
            autoFocus
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                setText(entry.text)
                setEditing(false)
              }
            }}
          />
          <div className="flex gap-2">
            <Button
              type="submit"
              size="sm"
              variant="primary"
              loading={save.isPending}
              disabled={!trimmed}
            >
              {t('memory.save')}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                setText(entry.text)
                setEditing(false)
              }}
            >
              {t('memory.cancel')}
            </Button>
          </div>
        </form>
      </li>
    )
  }

  return (
    <li className="flex items-start gap-3 px-3 py-2.5">
      <div className="grid min-w-0 flex-1 gap-2">
        <p className="text-sm break-words text-fg">{entry.text}</p>
        {forget.isError ? <FormAlert>{describe(forget.error)}</FormAlert> : null}
      </div>
      <div className="flex shrink-0 gap-1">
        <Button size="xs" variant="ghost" onClick={() => setEditing(true)}>
          {t('memory.edit')}
        </Button>
        <Button
          size="xs"
          variant="ghost"
          loading={forget.isPending}
          aria-label={t('memory.forgetLabel', { text: entry.text })}
          onClick={() => forget.mutate()}
        >
          {t('memory.forget')}
        </Button>
      </div>
    </li>
  )
}

function AddForm({
  workspaces,
  many,
  userId,
}: {
  workspaces: { id: string; name: string }[]
  many: boolean
  userId: string
}) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const describe = useMemoryError()
  const [workspaceId, setWorkspaceId] = useState(workspaces[0]!.id)
  const [text, setText] = useState('')
  const trimmed = text.trim()

  const add = useMutation({
    mutationFn: (sent: { userId: string; workspaceId: string; text: string }) =>
      unwrap(
        api.POST('/api/v1/me/memory', {
          body: { workspace_id: sent.workspaceId, text: sent.text },
        }),
      ),
    onSuccess: (saved, sent) => {
      // Under the account that added it, and only while its list is still kept: one signed
      // out meanwhile has had it dropped, and nobody else's list ever takes it.
      const key = personalMemoryKey(sent.userId)
      if (queryClient.getQueryData<Entry[]>(key)) {
        queryClient.setQueryData<Entry[]>(key, (all) => (all ? [...all, saved] : all))
      } else {
        // A list that never loaded is read again while it is shown.
        void queryClient.invalidateQueries({ queryKey: key, exact: true, refetchType: 'active' })
      }
      setText('')
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    if (trimmed) add.mutate({ userId, workspaceId, text: trimmed })
  }

  return (
    <form onSubmit={submit} noValidate className="grid gap-3">
      {add.isError ? <FormAlert>{describe(add.error)}</FormAlert> : null}
      {many ? (
        <FormField label={t('memory.workspace')}>
          <Select value={workspaceId} onChange={(event) => setWorkspaceId(event.target.value)}>
            {workspaces.map((workspace) => (
              <option key={workspace.id} value={workspace.id}>
                {workspace.name}
              </option>
            ))}
          </Select>
        </FormField>
      ) : null}
      <FormField label={t('memory.add')} help={t('memory.addHelp')}>
        <Input
          value={text}
          maxLength={MAX_LENGTH}
          placeholder={t('memory.placeholder')}
          onChange={(event) => setText(event.target.value)}
        />
      </FormField>
      <div>
        <Button type="submit" loading={add.isPending} disabled={!trimmed}>
          {t('memory.remember')}
        </Button>
      </div>
    </form>
  )
}
