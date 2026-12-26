import { Plus, X } from 'lucide-react'
import { useMutation } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Dialog, DialogBody, DialogContent, DialogHeader } from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, SearchField } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { GIF_MAX_MB, gifFile, gifName, useAddGif, useGifs, useRemoveGif } from './gifs'
import type { Gif } from './gifs'

const touch = 'max-[760px]:h-11'

/** The GIFs of the workspace: pick one for the message, add one, take one away. */
export function GifDialog({
  onPick,
  onClose,
}: {
  onPick: (file: File) => void
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const gifs = useGifs()
  const add = useAddGif()
  const remove = useRemoveGif()
  const input = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')
  const [image, setImage] = useState<File | null>(null)
  const [name, setName] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const [removing, setRemoving] = useState<string | null>(null)
  const pick = useMutation({
    mutationFn: gifFile,
    onSuccess: (file) => {
      onPick(file)
      onClose()
    },
  })
  const needle = query.trim().toLocaleLowerCase()
  const items = (gifs.data?.items ?? []).filter((gif) =>
    gif.name.toLocaleLowerCase().includes(needle),
  )
  const error = add.error ?? remove.error ?? pick.error

  function choose(file: File | undefined) {
    if (!file) return
    add.reset()
    if (file.type !== 'image/gif') return setProblem(t('gif.notGif'))
    if (file.size > GIF_MAX_MB * 1024 * 1024)
      return setProblem(t('gif.tooLarge', { mb: GIF_MAX_MB }))
    setProblem(null)
    setImage(file)
    setName(gifName(file.name))
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!image || !name.trim() || add.isPending) return
    add.mutate(
      { name: name.trim(), image },
      {
        onSuccess: () => {
          setImage(null)
          setQuery('')
        },
      },
    )
  }

  const tile = (gif: Gif) => (
    <li key={gif.id} className="group/gif relative">
      <button
        type="button"
        disabled={pick.isPending}
        onClick={() => pick.mutate(gif)}
        className="block w-full cursor-pointer overflow-hidden rounded-md bg-muted text-left outline-none focus-visible:shadow-focus"
      >
        <img
          src={gif.url}
          alt=""
          loading="lazy"
          className="aspect-square w-full object-cover transition-opacity duration-(--duration-fast) group-hover/gif:opacity-85"
        />
        <span className="block truncate px-2 py-1 text-xs text-fg-muted">{gif.name}</span>
      </button>
      {gif.can_remove ? (
        removing === gif.id ? (
          <span className="absolute inset-x-1 top-1 flex justify-end">
            <Button
              size="xs"
              variant="destructive"
              className={touch}
              autoFocus
              loading={remove.isPending}
              onBlur={() => setRemoving(null)}
              onClick={() => remove.mutate(gif.id, { onSettled: () => setRemoving(null) })}
            >
              {t('gif.removeConfirm')}
            </Button>
          </span>
        ) : (
          <button
            type="button"
            aria-label={t('gif.remove', { name: gif.name })}
            onClick={() => setRemoving(gif.id)}
            className="absolute top-1 right-1 grid size-7 cursor-pointer place-items-center rounded-sm bg-raised text-fg-muted opacity-0 shadow-pop outline-none group-hover/gif:opacity-100 hover:text-fg focus-visible:opacity-100 focus-visible:shadow-focus max-[760px]:size-9 max-[760px]:opacity-100"
          >
            <X aria-hidden className="size-3.5" />
          </button>
        )
      ) : null}
    </li>
  )

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-140" aria-describedby={undefined}>
        <DialogHeader title={t('gif.title')} />
        <DialogBody className="grid gap-3 space-y-0 text-fg">
          {error ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
          {image ? (
            <form onSubmit={submit} noValidate className="flex flex-wrap items-end gap-2">
              <FormField label={t('gif.name')} className="min-w-48 flex-1">
                <Input
                  autoFocus
                  value={name}
                  maxLength={80}
                  autoComplete="off"
                  onChange={(event) => setName(event.target.value)}
                />
              </FormField>
              <Button
                type="submit"
                variant="primary"
                className={touch}
                loading={add.isPending}
                disabled={!name.trim()}
              >
                {t('gif.save')}
              </Button>
              <Button variant="ghost" className={touch} onClick={() => setImage(null)}>
                {t('composer.cancel')}
              </Button>
            </form>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              {gifs.data?.items.length ? (
                <div className="min-w-40 flex-1">
                  <SearchField
                    label={t('gif.search')}
                    placeholder={t('gif.search')}
                    value={query}
                    onValueChange={setQuery}
                  />
                </div>
              ) : null}
              {gifs.data?.can_add ? (
                <Button className={touch} onClick={() => input.current?.click()}>
                  <Plus aria-hidden />
                  {t('gif.add')}
                </Button>
              ) : null}
            </div>
          )}
          <input
            ref={input}
            type="file"
            hidden
            accept="image/gif"
            onChange={(event) => {
              choose(event.target.files?.[0])
              event.target.value = ''
            }}
          />
          {problem ? (
            <p role="alert" className="text-sm text-danger-text">
              {problem}
            </p>
          ) : null}
          {gifs.isError ? (
            <LoadError error={gifs.error} onRetry={() => void gifs.refetch()} />
          ) : gifs.isPending ? (
            <Skeleton className="h-32" />
          ) : items.length ? (
            <ul className="grid max-h-[50dvh] grid-cols-2 gap-2 overflow-y-auto p-0.5 sm:grid-cols-3">
              {items.map(tile)}
            </ul>
          ) : (
            <p className="py-4 text-sm text-fg-muted">
              {t(needle ? 'gif.noMatch' : gifs.data.can_add ? 'gif.empty' : 'gif.emptyReader')}
            </p>
          )}
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}
