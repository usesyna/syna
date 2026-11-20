import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ImagePlus, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { ChoiceList } from '@/components/ChoiceList'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { SettingsPage } from '@/features/settings/SettingsPage'
import { isAdminRole } from '@/api/hooks'
import { settingsKeys, useWorkspaceRules, useWorkspaceSettings } from '@/features/settings/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatDateTime } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { usePeopleDirectory } from '../people'
import {
  EMOJI_LIMITS,
  EMOJI_NAME,
  EMOJI_TYPES,
  fileProblem,
  nameFromFile,
  useAddEmoji,
  useCustomEmojiList,
  useRemoveEmoji,
} from './custom'
import type { CustomEmoji } from './custom'

/** What went wrong with an upload, in a sentence that says what to do. */
function uploadProblem(error: unknown, t: (key: string, options?: object) => string): string {
  if (isApiError(error, 429)) {
    return t('emojiAdmin.errors.throttled', { seconds: error.retryAfter ?? 30 })
  }
  if (isApiError(error)) {
    switch (error.code) {
      case 'emoji.name_taken':
        return t('emojiAdmin.errors.nameTaken')
      case 'emoji.invalid_name':
        return t('emojiAdmin.errors.invalidName')
      case 'emoji.standard_name':
        return t('emojiAdmin.errors.standardName')
      case 'emoji.too_large':
        return t('emojiAdmin.errors.tooLarge', { kb: EMOJI_LIMITS.bytes / 1024 })
      case 'emoji.too_many_pixels':
        return t('emojiAdmin.errors.tooManyPixels', { pixels: EMOJI_LIMITS.pixels })
      case 'emoji.invalid_image':
        return t('emojiAdmin.errors.invalidImage')
      case 'emoji.not_allowed':
        return t('emojiAdmin.errors.notAllowed')
    }
    // The workspace holds as many as it may: whatever code the server gives it.
    if (/limit|cap|too_many_emoji|max/.test(error.code ?? '') && error.code?.startsWith('emoji.')) {
      return t('emojiAdmin.errors.limit')
    }
  }
  return errorMessage(error)
}

/** Workspace settings, Emoji: who may add, the set, a form to add one, removal. */
export function EmojiSettingsPage() {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const list = useCustomEmojiList(workspace.id)
  // Owners and admins choose who adds; the other members add when everyone may.
  const admin = isAdminRole(workspace.role)
  const rules = useWorkspaceRules(workspace.id, !admin)
  const mayAdd = admin || rules.data?.custom_emoji === 'everyone'

  return (
    <SettingsPage title={t('emojiAdmin.title')} lead={t('emojiAdmin.lead')}>
      <div className="grid max-w-160 gap-10">
        {mayAdd ? <AddForm workspaceId={workspace.id} existing={list.data ?? []} /> : null}
        <section aria-labelledby="emoji-set" className="grid gap-3">
          <h2 id="emoji-set" className="font-display text-xl font-semibold tracking-heading">
            {t('emojiAdmin.setTitle')}
          </h2>
          {list.isPending ? (
            <ListLoading rows={3} />
          ) : list.isError ? (
            <LoadError
              error={list.error}
              onRetry={() => void list.refetch()}
              className="p-0 sm:p-0"
            />
          ) : list.data.length === 0 ? (
            <EmptyState
              title={t('emojiAdmin.emptyTitle')}
              description={t('emojiAdmin.emptyBody')}
            />
          ) : (
            <EmojiTable items={list.data} workspaceId={workspace.id} />
          )}
        </section>
        {admin ? <WhoMayAdd workspaceId={workspace.id} /> : null}
      </div>
    </SettingsPage>
  )
}

function AddForm({ workspaceId, existing }: { workspaceId: string; existing: CustomEmoji[] }) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const add = useAddEmoji(workspaceId)
  const input = useRef<HTMLInputElement>(null)
  const [name, setName] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [touched, setTouched] = useState(false)

  const preview = useMemo(() => (file ? URL.createObjectURL(file) : null), [file])
  useEffect(
    () => () => {
      if (preview) URL.revokeObjectURL(preview)
    },
    [preview],
  )

  const taken = existing.some((emoji) => emoji.name === name)
  const nameProblem = !name
    ? t('emojiAdmin.errors.nameRequired')
    : !EMOJI_NAME.test(name)
      ? t('emojiAdmin.errors.invalidName')
      : taken
        ? t('emojiAdmin.errors.nameTaken')
        : null

  async function choose(chosen: File | undefined) {
    setProblem(null)
    if (!chosen) return
    const wrong = fileProblem(chosen)
    if (wrong === 'type') return setProblem(t('emojiAdmin.errors.type'))
    if (wrong === 'size')
      return setProblem(t('emojiAdmin.errors.tooLarge', { kb: EMOJI_LIMITS.bytes / 1024 }))
    // Pixels are checked by looking at the picture, before anything is sent.
    const size = await new Promise<{ w: number; h: number } | null>((resolve) => {
      const url = URL.createObjectURL(chosen)
      const image = new Image()
      image.onload = () => {
        URL.revokeObjectURL(url)
        resolve({ w: image.naturalWidth, h: image.naturalHeight })
      }
      image.onerror = () => {
        URL.revokeObjectURL(url)
        resolve(null)
      }
      image.src = url
    })
    if (!size) return setProblem(t('emojiAdmin.errors.invalidImage'))
    if (size.w > EMOJI_LIMITS.pixels || size.h > EMOJI_LIMITS.pixels) {
      return setProblem(t('emojiAdmin.errors.tooManyPixels', { pixels: EMOJI_LIMITS.pixels }))
    }
    setFile(chosen)
    if (!name) setName(nameFromFile(chosen.name))
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (nameProblem || !file) return
    add.mutate(
      { name, image: file },
      {
        onSuccess: () => {
          notify({ title: t('emojiAdmin.added', { name }) })
          setName('')
          setFile(null)
          setTouched(false)
        },
      },
    )
  }

  return (
    <form onSubmit={submit} noValidate className="grid gap-4" aria-labelledby="emoji-add">
      <h2 id="emoji-add" className="font-display text-xl font-semibold tracking-heading">
        {t('emojiAdmin.addTitle')}
      </h2>
      {add.isError ? <FormAlert>{uploadProblem(add.error, t as never)}</FormAlert> : null}
      <div className="flex flex-wrap items-start gap-4">
        <button
          type="button"
          onClick={() => input.current?.click()}
          aria-label={t('emojiAdmin.choose')}
          className="grid size-16 shrink-0 cursor-pointer place-items-center rounded-lg border border-dashed border-border-control bg-subtle text-fg-subtle transition-colors duration-(--duration-fast) hover:border-fg-subtle focus-visible:shadow-focus focus-visible:outline-none"
        >
          {preview ? (
            <img src={preview} alt="" className="size-12 object-contain" />
          ) : (
            <ImagePlus aria-hidden className="size-5" />
          )}
        </button>
        <input
          ref={input}
          type="file"
          hidden
          accept={EMOJI_TYPES.join(',')}
          onChange={(event) => {
            void choose(event.target.files?.[0])
            event.target.value = ''
          }}
        />
        <FormField
          label={t('emojiAdmin.name')}
          help={t('emojiAdmin.nameHelp')}
          error={touched ? nameProblem : null}
          className="min-w-56 flex-1"
        >
          <Input
            value={name}
            onChange={(event) => setName(event.target.value.toLowerCase())}
            placeholder="party-parrot"
            autoComplete="off"
            spellCheck={false}
          />
        </FormField>
      </div>
      <p
        className={problem ? 'text-sm text-danger-text' : 'text-xs text-fg-subtle'}
        role={problem ? 'alert' : undefined}
      >
        {problem ??
          t('emojiAdmin.limits', { kb: EMOJI_LIMITS.bytes / 1024, pixels: EMOJI_LIMITS.pixels })}
      </p>
      {touched && !file ? (
        <p role="alert" className="text-sm text-danger-text">
          {t('emojiAdmin.errors.fileRequired')}
        </p>
      ) : null}
      <div>
        <Button type="submit" variant="primary" loading={add.isPending}>
          {t('emojiAdmin.add')}
        </Button>
      </div>
    </form>
  )
}

function EmojiTable({ items, workspaceId }: { items: CustomEmoji[]; workspaceId: string }) {
  const { t, i18n } = useTranslation('conversations')
  const notify = useToast()
  const people = usePeopleDirectory()
  const remove = useRemoveEmoji(workspaceId)
  const [removing, setRemoving] = useState<CustomEmoji | null>(null)
  return (
    <>
      <ul className="divide-y divide-border border-y border-border">
        {items.map((emoji) => (
          <li key={emoji.id} className="flex items-center gap-3 py-2.5">
            <img src={emoji.url} alt="" className="size-8 shrink-0 object-contain" />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-mono text-sm font-medium">:{emoji.name}:</span>
              <span className="block truncate text-xs text-fg-subtle">
                {t('emojiAdmin.addedBy', {
                  name: people.name(emoji.created_by_id) ?? t('people.someone'),
                  when: formatDateTime(emoji.created_at, i18n.language),
                })}
              </span>
            </span>
            <Button
              size="sm"
              variant="ghost"
              className="text-danger-text"
              onClick={() => setRemoving(emoji)}
            >
              <Trash2 aria-hidden />
              {t('emojiAdmin.remove')}
            </Button>
          </li>
        ))}
      </ul>
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => (open ? null : setRemoving(null))}
        title={t('emojiAdmin.removeTitle', { name: removing?.name ?? '' })}
        confirmLabel={t('emojiAdmin.remove')}
        destructive
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          removing &&
          remove.mutate(removing.id, {
            onSuccess: () => {
              notify({ title: t('emojiAdmin.removed', { name: removing.name }) })
              setRemoving(null)
            },
          })
        }
      >
        <p>{t('emojiAdmin.removeBody')}</p>
      </ConfirmDialog>
    </>
  )
}

type Who = 'everyone' | 'admins'

function WhoMayAdd({ workspaceId }: { workspaceId: string }) {
  const { t } = useTranslation('conversations')
  const queryClient = useQueryClient()
  const settings = useWorkspaceSettings(workspaceId)
  const change = useMutation({
    mutationFn: (value: Who) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspaceId } },
          body: { custom_emoji: value },
        }),
      ),
    onSuccess: (updated) => queryClient.setQueryData(settingsKeys.settings(workspaceId), updated),
  })
  if (!settings.data) return null
  return (
    <section className="grid gap-3 border-t border-border pt-8">
      {change.isError ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
      <ChoiceList<Who>
        legend={t('emojiAdmin.whoTitle')}
        help={t('emojiAdmin.whoHelp')}
        value={settings.data.custom_emoji}
        onValueChange={(value) => change.mutate(value)}
        choices={[
          {
            value: 'everyone',
            label: t('emojiAdmin.whoEveryone'),
            description: t('emojiAdmin.whoEveryoneHelp'),
          },
          {
            value: 'admins',
            label: t('emojiAdmin.whoAdmins'),
            description: t('emojiAdmin.whoAdminsHelp'),
          },
        ]}
      />
    </section>
  )
}
