import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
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
import { Select, Textarea } from '@/components/ui/Input'
import { useConversations } from '../api'
import type { Conversation, Message } from '../api'
import { conversationTitle } from '../names'
import type { PeopleDirectory } from '../people'

/** Sends a message to another conversation, quoted, with a word of one's own. */
export function ForwardDialog({
  message,
  conversation,
  people,
  onClose,
  onDone,
  restoreFocus,
}: {
  message: Message
  conversation: Conversation
  people: PeopleDirectory
  onClose: () => void
  onDone: (text: string) => void
  restoreFocus: () => void
}) {
  const { t } = useTranslation('conversations')
  const { t: common } = useTranslation()
  const [target, setTarget] = useState('')
  const [body, setBody] = useState('')
  const places = (useConversations(conversation.workspace_id).data ?? [])
    .filter((item) => !item.archived_at && item.id !== message.conversation_id)
    .map((item) => ({
      id: item.id,
      title: `${item.kind === 'channel' ? '#' : ''}${conversationTitle(item, people, t)}`,
    }))
    .sort((a, b) => a.title.localeCompare(b.title))
  const forward = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/messages/{message_id}/forward', {
          params: { path: { message_id: message.id } },
          body: { conversation_id: target, body: body.trim() },
        }),
      ),
    onSuccess: () => {
      onDone(t('forward.done', { name: places.find((item) => item.id === target)?.title }))
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="w-110" onCloseAutoFocus={restoreFocus}>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (target && !forward.isPending) forward.mutate()
          }}
        >
          <DialogHeader title={t('forward.title')} />
          <DialogBody className="grid gap-3">
            <DialogDescription className="text-sm">{t('forward.lead')}</DialogDescription>
            {forward.isError ? <FormAlert>{errorMessage(forward.error)}</FormAlert> : null}
            <FormField label={t('forward.where')}>
              <Select required value={target} onChange={(event) => setTarget(event.target.value)}>
                <option value="">{t('forward.choose')}</option>
                {places.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.title}
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField label={t('forward.note')} optional>
              <Textarea rows={3} value={body} onChange={(event) => setBody(event.target.value)} />
            </FormField>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost">{common('ui.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" disabled={!target} loading={forward.isPending}>
              {t('forward.confirm')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
