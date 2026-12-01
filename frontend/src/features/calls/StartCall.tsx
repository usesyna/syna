import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Video } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router'
import { errorMessage } from '@/api/errors'
import { hasCapability, useInstance } from '@/api/hooks'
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
import { useConnectGoogle } from '@/features/google/api'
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

/** Why the dialog asks: a host the workspace refused (`''` for none), or Google. */
type Asking = { host: string } | { google: 'connect' | 'reconnect' }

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
  const [asking, setAsking] = useState<Asking | null>(null)
  const start = useMutation({
    mutationFn: () => startCall(conversation.id, threadRootId),
    onSuccess: (message) => applyMessage(queryClient, message),
    onError: (error) => {
      if (isCode(error, 'call.link_required')) setAsking({ host: '' })
      else if (isCode(error, 'call.host_not_allowed'))
        setAsking({ host: String(error.params.host ?? '') })
      else if (isCode(error, 'call.google_required')) setAsking({ google: 'connect' })
      else if (isCode(error, 'call.google_reconnect')) setAsking({ google: 'reconnect' })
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
        refusedHost={asking && 'host' in asking ? asking.host || null : null}
        google={asking && 'google' in asking ? asking.google : null}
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
  google,
  workspaceId,
  onOpenChange,
  onSaved,
}: {
  open: boolean
  refusedHost: string | null
  /** Calls here create Google Meet meetings: connecting Google comes first. */
  google: 'connect' | 'reconnect' | null
  workspaceId: string
  onOpenChange: (open: boolean) => void
  onSaved: () => void
}) {
  const { t } = useTranslation('calls')
  const { pathname, search } = useLocation()
  const canConnect = hasCapability(useInstance().data, 'google_sign_in')
  const save = useSaveMeetingLink()
  const connect = useConnectGoogle()
  const [url, setUrl] = useState('')
  const [showErrors, setShowErrors] = useState(false)
  const missing = !url.trim()
  // Google refused a connection the person has: a link of their own would not be used, since
  // the call goes to Google first, so only connecting again is offered.
  const asksLink = google !== 'reconnect'

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!asksLink) return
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
          connect.reset()
          setShowErrors(false)
        }
        onOpenChange(next)
      }}
    >
      <DialogContent>
        <form onSubmit={submit} noValidate>
          <DialogHeader title={google ? t('google.dialogTitle') : t('link.dialogTitle')} />
          <DialogBody>
            <DialogDescription className="text-sm">
              {google === 'reconnect'
                ? t('google.reconnectLead')
                : google
                  ? t('google.connectLead')
                  : refusedHost
                    ? t('link.notAllowedLead', { host: refusedHost })
                    : t('link.dialogLead')}
            </DialogDescription>
            {google && canConnect ? (
              <div className={asksLink ? 'grid gap-3 border-b border-border pb-4' : undefined}>
                {connect.isError ? <FormAlert>{errorMessage(connect.error)}</FormAlert> : null}
                <div>
                  <Button
                    type="button"
                    variant="primary"
                    loading={connect.isPending || connect.isSuccess}
                    onClick={() => connect.mutate({ next: pathname + search })}
                  >
                    {google === 'reconnect' ? t('google.reconnect') : t('google.connect')}
                  </Button>
                </div>
                {asksLink ? <p className="text-sm text-fg-muted">{t('google.orLink')}</p> : null}
              </div>
            ) : null}
            {asksLink && save.isError && !fieldError(save.error) ? (
              <FormAlert>{callError(save.error, t)}</FormAlert>
            ) : null}
            {asksLink ? (
              <>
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
              </>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              {t('link.cancel')}
            </Button>
            {asksLink ? (
              <Button
                type="submit"
                variant={google && canConnect ? 'secondary' : 'primary'}
                loading={save.isPending}
              >
                {t('link.saveAndStart')}
              </Button>
            ) : null}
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
