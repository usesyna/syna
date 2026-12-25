import { Plus, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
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
import { Input } from '@/components/ui/Input'
import {
  EMOJI_LIMITS,
  EMOJI_NAME,
  EMOJI_TYPES,
  fileProblem,
  nameFromFile,
  useAddEmoji,
  useCustomEmojiList,
  useRemoveEmoji,
} from '@/features/conversations/emoji/custom'
import type { CustomEmoji } from '@/features/conversations/emoji/custom'
import { usePeopleDirectory } from '@/features/conversations/people'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatDateTime } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Ask, LineFailed, touch } from '../pieces'

const KB = EMOJI_LIMITS.bytes / 1024
/** How many pictures fit in the value of the line. */
const SHOWN = 8

export function EmojiLine({ everyone }: { everyone: boolean }) {
  const { t } = useTranslation('settings')
  const { t: tChat, i18n } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const list = useCustomEmojiList(workspace.id)
  const people = usePeopleDirectory()
  const notify = useToast()
  const remove = useRemoveEmoji(workspace.id)
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<CustomEmoji | null>(null)
  const manages = isAdminRole(workspace.role)
  const items = list.data
  if (list.isError) return <LineFailed id="ws.emoji" query={list} />
  return (
    <>
      <Line
        id="ws.emoji"
        value={
          items &&
          (items.length ? (
            <span className="flex flex-wrap items-center gap-2">
              {items.slice(0, SHOWN).map((emoji) => (
                <img
                  key={emoji.id}
                  src={emoji.url}
                  alt={emoji.name}
                  className="size-5 object-contain"
                />
              ))}
              {items.length > SHOWN ? (
                <span className="text-sm text-fg-muted">+{items.length - SHOWN}</span>
              ) : null}
            </span>
          ) : (
            t('wsChat.emoji.none')
          ))
        }
      >
        <div className="grid gap-3">
          {items?.length ? (
            <ul className="flex flex-wrap gap-1.5">
              {items.map((emoji) => (
                <li
                  key={emoji.id}
                  title={tChat('emojiAdmin.addedBy', {
                    name: people.name(emoji.created_by_id) ?? tChat('people.someone'),
                    when: formatDateTime(emoji.created_at, i18n.language),
                  })}
                  className="flex min-h-8 items-center gap-2 rounded-sm bg-muted pl-2 text-sm max-[760px]:min-h-11"
                >
                  <img src={emoji.url} alt="" className="size-5 object-contain" />
                  <span className={manages ? undefined : 'pr-2.5'}>:{emoji.name}:</span>
                  {manages ? (
                    <button
                      type="button"
                      aria-label={t('wsChat.emoji.remove', { name: emoji.name })}
                      onClick={() => setRemoving(emoji)}
                      className="grid size-8 cursor-pointer place-items-center rounded-sm text-fg-subtle outline-none hover:text-fg focus-visible:shadow-focus max-[760px]:size-11"
                    >
                      <X aria-hidden className="size-3.5" />
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          {manages || everyone ? (
            <Button
              className={`justify-self-start ${touch}`}
              onClick={() => {
                setAdding(true)
              }}
            >
              <Plus aria-hidden />
              {t('wsChat.emoji.add')}
            </Button>
          ) : (
            <Help>{t('wsChat.emoji.onlyManagers')}</Help>
          )}
        </div>
      </Line>
      {adding ? (
        <AddEmoji
          existing={items ?? []}
          onClose={() => setAdding(false)}
          onAdded={(emoji) => {
            setAdding(false)
            notify({
              title: t('wsChat.emoji.added', { name: emoji.name }),
              // Taking it off again is for who manages the workspace.
              action: manages
                ? { label: t('page.undo'), onClick: () => remove.mutate(emoji.id) }
                : undefined,
            })
          }}
        />
      ) : null}
      <Ask
        open={removing !== null}
        onOpenChange={(open) => (open ? null : setRemoving(null))}
        title={t('wsChat.emoji.removeTitle', { name: removing?.name })}
        confirmLabel={t('wsChat.emoji.removeConfirm')}
        destructive
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          removing &&
          remove.mutate(removing.id, {
            onSuccess: () => {
              setRemoving(null)
              notify({ title: t('wsChat.emoji.removed') })
            },
          })
        }
      >
        <p>{t('wsChat.emoji.removeBody', { name: removing?.name })}</p>
      </Ask>
    </>
  )
}

/** What went wrong with an upload, in a sentence that says what to do. */
function useUploadProblem() {
  const { t } = useTranslation('conversations')
  return (error: unknown): string => {
    if (isApiError(error, 429))
      return t('emojiAdmin.errors.throttled', { seconds: error.retryAfter ?? 30 })
    if (!isApiError(error)) return errorMessage(error)
    switch (error.code) {
      case 'emoji.name_taken':
        return t('emojiAdmin.errors.nameTaken')
      case 'emoji.invalid_name':
        return t('emojiAdmin.errors.invalidName')
      case 'emoji.standard_name':
        return t('emojiAdmin.errors.standardName')
      case 'emoji.too_large':
        return t('emojiAdmin.errors.tooLarge', { kb: KB })
      case 'emoji.too_many_pixels':
        return t('emojiAdmin.errors.tooManyPixels', { pixels: EMOJI_LIMITS.pixels })
      case 'emoji.invalid_image':
        return t('emojiAdmin.errors.invalidImage')
      case 'emoji.not_allowed':
        return t('emojiAdmin.errors.notAllowed')
    }
    // The workspace holds as many as it may, whatever code the server gives it.
    if (/^emoji\..*(limit|cap|too_many|max)/.test(error.code ?? ''))
      return t('emojiAdmin.errors.limit')
    return errorMessage(error)
  }
}

/** The size of a picture, or null when it is not one the browser can read. */
function measure(file: File): Promise<{ width: number; height: number } | null> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const image = new Image()
    const done = (size: { width: number; height: number } | null) => {
      URL.revokeObjectURL(url)
      resolve(size)
    }
    image.onload = () => done({ width: image.naturalWidth, height: image.naturalHeight })
    image.onerror = () => done(null)
    image.src = url
  })
}

function AddEmoji({
  existing,
  onClose,
  onAdded,
}: {
  existing: CustomEmoji[]
  onClose: () => void
  onAdded: (emoji: CustomEmoji) => void
}) {
  const { t } = useTranslation('settings')
  const { t: tChat } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const add = useAddEmoji(workspace.id)
  const uploadProblem = useUploadProblem()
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
  const nameProblem = !name
    ? tChat('emojiAdmin.errors.nameRequired')
    : !EMOJI_NAME.test(name)
      ? tChat('emojiAdmin.errors.invalidName')
      : existing.some((emoji) => emoji.name === name)
        ? tChat('emojiAdmin.errors.nameTaken')
        : null
  const pictureProblem =
    problem ?? (touched && !file ? tChat('emojiAdmin.errors.fileRequired') : null)

  async function choose(chosen: File | undefined) {
    if (!chosen) return
    setProblem(null)
    const wrong = fileProblem(chosen)
    if (wrong === 'type') return setProblem(tChat('emojiAdmin.errors.type'))
    if (wrong === 'size') return setProblem(tChat('emojiAdmin.errors.tooLarge', { kb: KB }))
    // Pixels are checked by looking at the picture, before anything is sent.
    const size = await measure(chosen)
    if (!size) return setProblem(tChat('emojiAdmin.errors.invalidImage'))
    if (Math.max(size.width, size.height) > EMOJI_LIMITS.pixels)
      return setProblem(tChat('emojiAdmin.errors.tooManyPixels', { pixels: EMOJI_LIMITS.pixels }))
    setFile(chosen)
    if (!name) setName(nameFromFile(chosen.name))
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (nameProblem || !file) return
    add.mutate({ name, image: file }, { onSuccess: onAdded })
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-110" aria-describedby={undefined}>
        <DialogHeader title={t('wsChat.emoji.add')} />
        <form onSubmit={submit} noValidate>
          <DialogBody className="grid gap-4 space-y-0 text-fg">
            {add.isError ? <FormAlert>{uploadProblem(add.error)}</FormAlert> : null}
            <div className="grid gap-1.5">
              <span className="text-sm font-semibold">{t('wsChat.emoji.picture')}</span>
              <div className="flex items-center gap-3">
                {preview ? (
                  <img
                    src={preview}
                    alt=""
                    className="size-11 rounded-md bg-muted object-contain p-1.5"
                  />
                ) : null}
                <Button className={touch} onClick={() => input.current?.click()}>
                  {t('wsChat.emoji.choose')}
                </Button>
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
              </div>
              {pictureProblem ? (
                <p role="alert" className="text-xs text-danger-text">
                  {pictureProblem}
                </p>
              ) : (
                <p className="text-xs text-fg-subtle">
                  {t('wsChat.emoji.limits', { kb: KB, pixels: EMOJI_LIMITS.pixels })}
                </p>
              )}
            </div>
            <FormField
              label={t('wsChat.emoji.name')}
              help={t('wsChat.emoji.nameHelp', { name: name || t('wsChat.emoji.example') })}
              error={touched ? nameProblem : null}
            >
              <Input
                value={name}
                onChange={(event) => setName(event.target.value.toLowerCase())}
                placeholder={t('wsChat.emoji.namePlaceholder')}
                autoComplete="off"
                spellCheck={false}
                maxLength={48}
              />
            </FormField>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost" className={touch}>
                {t('page.cancel')}
              </Button>
            </DialogClose>
            <Button type="submit" variant="primary" className={touch} loading={add.isPending}>
              {t('wsChat.emoji.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
