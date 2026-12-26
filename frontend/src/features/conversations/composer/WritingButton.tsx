import { useMutation } from '@tanstack/react-query'
import { ArrowUp, RotateCcw, Sparkles } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Button, IconButton } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { Skeleton } from '@/components/ui/Skeleton'
import { MessageBody } from '../message/MessageBody'

type Wish = Pick<Schemas['RewriteRequest'], 'action' | 'request'>

const REWRITES = [
  'shorter',
  'longer',
  'clearer',
  'formal',
  'friendly',
  'direct',
  'correct',
] as const
const LANGUAGES = ['english', 'italian', 'french', 'german', 'spanish', 'portuguese'] as const

/** Changes the message being written with the model of the workspace: a proposal, then a choice. */
export function WritingButton({
  conversationId,
  me,
  disabled,
  read,
  replace,
}: {
  conversationId: string
  me: string
  disabled: boolean
  /** The text of the composer, in Markdown. */
  read: () => string
  replace: (markdown: string) => void
}) {
  const { t } = useTranslation('conversations')
  const { t: tPages } = useTranslation('pages')
  const [open, setOpen] = useState(false)
  const [request, setRequest] = useState('')
  // The text changed after the proposal, here or on another device.
  const [stale, setStale] = useState(false)
  const write = useMutation({
    onMutate: () => setStale(false),
    mutationFn: async (wish: Wish) => {
      const text = read()
      const found = await unwrap(
        api.POST('/api/v1/conversations/{conversation_id}/rewrite', {
          params: { path: { conversation_id: conversationId } },
          body: { ...wish, text },
        }),
      )
      return { ...found, from: text }
    },
  })
  const wish = write.variables
  const change = (next: boolean) => {
    setOpen(next)
    if (!next) {
      setRequest('')
      write.reset()
    }
  }
  const state = write.data?.state
  const problem = write.isError
    ? errorMessage(write.error)
    : stale
      ? t('writing.changed')
      : state && state !== 'ready'
        ? t(`writing.state.${state}`)
        : null
  const action = (name: (typeof REWRITES)[number] | (typeof LANGUAGES)[number]) => (
    <Button
      key={name}
      size="sm"
      variant="ghost"
      className="w-full justify-start px-2 max-[760px]:h-11"
      onClick={() => write.mutate({ action: name })}
    >
      {tPages(`writing.actions.${name}`)}
    </Button>
  )
  return (
    <Popover open={open} onOpenChange={change}>
      <PopoverTrigger asChild>
        <IconButton label={t('writing.open')} icon={<Sparkles aria-hidden />} disabled={disabled} />
      </PopoverTrigger>
      <PopoverContent
        side="top"
        align="start"
        aria-label={t('writing.open')}
        className="w-[min(22rem,calc(100vw-1rem))] p-2 text-sm"
      >
        {wish ? (
          <section aria-label={tPages('writing.preview')} aria-busy={write.isPending}>
            <p className="truncate px-1 text-xs font-semibold text-fg-muted">
              {wish.request ?? tPages(`writing.actions.${wish.action}`)}
            </p>
            <div className="max-h-[40dvh] overflow-y-auto px-1 py-2">
              {write.isPending ? (
                <div className="grid gap-2">
                  <span role="status" className="sr-only">
                    {tPages('writing.working')}
                  </span>
                  <Skeleton className="w-5/6" />
                  <Skeleton className="w-2/3" />
                </div>
              ) : problem ? (
                <p role="alert" className="text-fg-muted">
                  {problem}
                </p>
              ) : (
                <MessageBody body={write.data?.text ?? ''} me={me} />
              )}
            </div>
            <div className="flex items-center gap-2 border-t border-border pt-2">
              {state === 'ready' && !stale ? (
                <Button
                  size="sm"
                  variant="primary"
                  className="max-[760px]:h-11"
                  onClick={() => {
                    if (read() !== write.data!.from) return setStale(true)
                    replace(write.data!.text)
                    change(false)
                  }}
                >
                  {tPages('writing.replace')}
                </Button>
              ) : null}
              <Button
                size="sm"
                variant="ghost"
                className="max-[760px]:h-11"
                onClick={() => write.reset()}
              >
                {tPages('writing.discard')}
              </Button>
              <IconButton
                size="sm"
                className="ml-auto"
                label={tPages('writing.retry')}
                icon={<RotateCcw aria-hidden />}
                disabled={write.isPending}
                onClick={() => write.mutate(wish)}
              />
            </div>
          </section>
        ) : (
          <>
            <form
              className="mb-2 flex items-center gap-1.5"
              onSubmit={(event) => {
                event.preventDefault()
                event.stopPropagation()
                if (request.trim()) write.mutate({ action: 'custom', request: request.trim() })
              }}
            >
              <Input
                aria-label={t('writing.ask')}
                placeholder={t('writing.ask')}
                value={request}
                maxLength={500}
                autoComplete="off"
                onChange={(event) => setRequest(event.target.value)}
              />
              <IconButton
                type="submit"
                variant="primary"
                label={t('writing.go')}
                icon={<ArrowUp aria-hidden />}
                disabled={!request.trim()}
              />
            </form>
            <div className="grid max-h-[45dvh] grid-cols-2 gap-x-1 overflow-y-auto">
              <div>
                <p className="px-2 py-1 text-xs font-semibold text-fg-subtle">
                  {tPages('writing.rewrite')}
                </p>
                {REWRITES.map(action)}
              </div>
              <div>
                <p className="px-2 py-1 text-xs font-semibold text-fg-subtle">
                  {tPages('writing.translate')}
                </p>
                {LANGUAGES.map(action)}
              </div>
            </div>
          </>
        )}
      </PopoverContent>
    </Popover>
  )
}
