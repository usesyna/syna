import { Plus, X } from 'lucide-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { FormField } from '@/components/ui/FormField'
import { Button, IconButton } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Input } from '@/components/ui/Input'
import { postPoll } from '../api'
import type { Conversation } from '../api'
import { applyMessage } from '../events'

const MOST = 10

export function PollDialog({
  conversation,
  rootId,
  onClose,
}: {
  conversation: Conversation
  rootId: string | null
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const { t: common } = useTranslation()
  const queryClient = useQueryClient()
  const nextId = useRef(2)
  const [question, setQuestion] = useState('')
  const [options, setOptions] = useState([
    { id: 0, text: '' },
    { id: 1, text: '' },
  ])
  const [multiple, setMultiple] = useState(false)
  const filled = options.map((option) => option.text.trim()).filter(Boolean)
  const repeated = new Set(filled.map((text) => text.toLowerCase())).size < filled.length
  const ready = Boolean(question.trim()) && filled.length >= 2 && !repeated
  const post = useMutation({
    mutationFn: () =>
      postPoll(conversation.id, {
        question: question.trim(),
        options: filled,
        multiple,
        thread_root_id: rootId,
      }),
    onSuccess: (message) => {
      applyMessage(queryClient, message)
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="w-110" aria-describedby={undefined}>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (ready && !post.isPending) post.mutate()
          }}
        >
          <DialogHeader title={t('poll.new')} />
          <DialogBody className="grid gap-4">
            {post.isError ? <FormAlert>{errorMessage(post.error)}</FormAlert> : null}
            <FormField label={t('poll.question')}>
              <Input
                autoFocus
                required
                value={question}
                maxLength={1000}
                onChange={(event) => setQuestion(event.target.value)}
              />
            </FormField>
            <fieldset className="grid gap-2">
              <legend className="mb-1.5 text-sm font-medium">{t('poll.options')}</legend>
              {options.map((option, index) => (
                <div key={option.id} className="flex items-center gap-1.5">
                  <Input
                    aria-label={t('poll.optionNumber', { number: index + 1 })}
                    value={option.text}
                    maxLength={200}
                    onChange={(event) =>
                      setOptions(
                        options.map((item) =>
                          item.id === option.id ? { ...item, text: event.target.value } : item,
                        ),
                      )
                    }
                  />
                  {options.length > 2 ? (
                    <IconButton
                      label={t('poll.removeOption', { number: index + 1 })}
                      icon={<X aria-hidden />}
                      onClick={() => setOptions(options.filter((item) => item.id !== option.id))}
                    />
                  ) : null}
                </div>
              ))}
              {repeated ? (
                <p role="alert" className="text-xs text-danger-text">
                  {t('poll.repeated')}
                </p>
              ) : null}
              {options.length < MOST ? (
                <Button
                  size="sm"
                  variant="ghost"
                  className="justify-self-start"
                  onClick={() => setOptions([...options, { id: nextId.current++, text: '' }])}
                >
                  <Plus aria-hidden />
                  {t('poll.addOption')}
                </Button>
              ) : null}
            </fieldset>
            <Checkbox
              checked={multiple}
              onCheckedChange={(value) => setMultiple(value === true)}
              label={t('poll.allowSeveral')}
            />
            <p className="text-xs text-fg-subtle">{t('poll.visible')}</p>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost">{common('ui.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" disabled={!ready} loading={post.isPending}>
              {t('poll.post')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
