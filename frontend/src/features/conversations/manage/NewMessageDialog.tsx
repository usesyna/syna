import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import type { Workspace } from '@/api/hooks'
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
import { paths } from '@/lib/paths'
import { useOpenDirect } from '../api'
import { usePeopleDirectory } from '../people'
import { PeoplePicker } from './PeoplePicker'

// The backend opens a conversation with at most this many other people.
const MAX_OTHERS = 8

/** A direct conversation with one person, or a group with a few. */
export function NewMessageDialog({
  workspace,
  onClose,
}: {
  workspace: Workspace
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const navigate = useNavigate()
  const people = usePeopleDirectory()
  const open = useOpenDirect(workspace.id)
  const [picked, setPicked] = useState<string[]>([])

  function start(userIds = picked) {
    open.mutate(
      userIds.filter((id) => id !== people.me),
      {
        onSuccess: (conversation) => {
          onClose()
          void navigate(paths.conversation(workspace.slug, conversation.id))
        },
      },
    )
  }

  return (
    <Dialog open onOpenChange={(value) => (value ? null : onClose())}>
      <DialogContent className="w-120">
        <DialogHeader title={t('direct.title')} />
        <DialogBody className="grid gap-3">
          <p className="text-sm text-fg-muted">{t('direct.lead')}</p>
          {open.isError ? <FormAlert>{errorMessage(open.error)}</FormAlert> : null}
          <PeoplePicker
            people={people}
            selected={picked}
            label={t('direct.to')}
            onToggle={(userId) =>
              setPicked((current) =>
                current.includes(userId)
                  ? current.filter((id) => id !== userId)
                  : current.length >= MAX_OTHERS
                    ? current
                    : [...current, userId],
              )
            }
          />
          <p className="text-xs text-fg-subtle">
            {picked.length > 1
              ? t('direct.groupNote', { count: picked.length + 1 })
              : t('direct.privateNote')}
          </p>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('composer.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            disabled={!picked.length}
            loading={open.isPending}
            onClick={() => start()}
          >
            {picked.length > 1 ? t('direct.startGroup') : t('direct.start')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
