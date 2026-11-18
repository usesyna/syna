import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Video } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { FormAlert } from '@/components/FormAlert'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { DropdownMenuItem } from '@/components/ui/DropdownMenu'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import type { Conversation } from '@/features/conversations/api'
import { applyMessage } from '@/features/conversations/events'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { callError, isCode, startCall, useSaveMeetingLink } from './api'

interface StartCall {
  /** Calls are on in the workspace and the person may post here. */
  available: boolean
  label: string
  pending: boolean
  start: () => void
  /** The dialog asking for the person's own link, to render once. */
  dialog: ReactNode
}

/**
 * Starting a call in a conversation, or in one of its threads: the server picks the link
 * (a fresh room, or the person's own); when it needs the person's own link first, a small
 * dialog asks for it and the call starts once it is saved.
 */
export function useStartCall(conversation: Conversation, threadRootId?: string): StartCall {
  const { t } = useTranslation('calls')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  // Null: closed; a string: open, with the host the workspace refused ('' for none).
  const [asking, setAsking] = useState<string | null>(null)
  const start = useMutation({
    mutationFn: () => startCall(conversation.id, threadRootId),
    onSuccess: (message) => applyMessage(queryClient, message),
    onError: (error) => {
      if (isCode(error, 'call.link_required')) setAsking('')
      else if (isCode(error, 'call.host_not_allowed')) setAsking(String(error.params.host ?? ''))
      else notify({ tone: 'error', title: t('start.failed'), description: callError(error, t) })
    },
  })
  const host = workspace.calls === 'rooms' ? workspace.call_room_host : null
  return {
    available: workspace.calls !== 'off' && !conversation.archived_at,
    label: threadRootId
      ? t('start.inThread')
      : host
        ? t('start.labelOn', { host })
        : t('start.label'),
    pending: start.isPending,
    start: () => {
      if (!start.isPending) start.mutate()
    },
    dialog: (
      <MeetingLinkDialog
        open={asking !== null}
        refusedHost={asking || null}
        workspaceId={workspace.id}
        onOpenChange={(open) => !open && setAsking(null)}
        onSaved={() => {
          setAsking(null)
          start.mutate()
        }}
      />
    ),
  }
}

/** The video button of a top bar or a thread, with its dialog. */
export function StartCallButton({
  conversation,
  threadRootId,
}: {
  conversation: Conversation
  threadRootId?: string
}) {
  const call = useStartCall(conversation, threadRootId)
  return (
    <>
      <CallIconButton call={call} />
      {call.dialog}
    </>
  )
}

export function CallIconButton({ call, className }: { call: StartCall; className?: string }) {
  if (!call.available) return null
  return (
    <IconButton
      label={call.label}
      icon={<Video aria-hidden />}
      onClick={call.start}
      aria-busy={call.pending || undefined}
      className={className}
    />
  )
}

/** The same action in a "more" menu, where the top bar has no room for it (phones). */
export function StartCallMenuItem({ call, className }: { call: StartCall; className?: string }) {
  const { t } = useTranslation('calls')
  if (!call.available) return null
  return (
    <DropdownMenuItem icon={<Video aria-hidden />} onSelect={call.start} className={className}>
      {t('start.label')}
    </DropdownMenuItem>
  )
}

function MeetingLinkDialog({
  open,
  refusedHost,
  workspaceId,
  onOpenChange,
  onSaved,
}: {
  open: boolean
  refusedHost: string | null
  workspaceId: string
  onOpenChange: (open: boolean) => void
  onSaved: () => void
}) {
  const { t } = useTranslation('calls')
  const save = useSaveMeetingLink()
  const [url, setUrl] = useState('')
  const [showErrors, setShowErrors] = useState(false)
  const missing = !url.trim()

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (missing) return
    save.mutate({ url: url.trim(), workspaceId }, { onSuccess: onSaved })
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) {
          save.reset()
          setShowErrors(false)
        }
        onOpenChange(next)
      }}
    >
      <DialogContent>
        <form onSubmit={submit} noValidate>
          <DialogHeader title={t('link.dialogTitle')} />
          <DialogBody>
            <DialogDescription className="text-sm">
              {refusedHost ? t('link.notAllowedLead', { host: refusedHost }) : t('link.dialogLead')}
            </DialogDescription>
            {save.isError && !fieldError(save.error) ? (
              <FormAlert>{callError(save.error, t)}</FormAlert>
            ) : null}
            <FormField
              label={t('link.label')}
              help={t('link.help')}
              error={
                showErrors && missing
                  ? t('link.required')
                  : fieldError(save.error)
                    ? callError(save.error, t)
                    : undefined
              }
            >
              <Input
                type="url"
                inputMode="url"
                value={url}
                placeholder={t('link.placeholder')}
                autoComplete="off"
                spellCheck={false}
                autoFocus
                maxLength={1000}
                onChange={(event) => setUrl(event.target.value)}
              />
            </FormField>
            <p className="text-xs text-fg-subtle">{t('link.privacy')}</p>
          </DialogBody>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              {t('link.cancel')}
            </Button>
            <Button type="submit" variant="primary" loading={save.isPending}>
              {t('link.saveAndStart')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** Errors about the link itself, said under the field. */
function fieldError(error: unknown): boolean {
  return isCode(error, 'call.link_invalid') || isCode(error, 'call.host_not_allowed')
}
