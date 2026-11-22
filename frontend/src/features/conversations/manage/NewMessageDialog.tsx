import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useMe, useWorkspaces } from '@/api/hooks'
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
import { Select } from '@/components/ui/Input'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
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
  split = false,
}: {
  workspace: Workspace
  onClose: () => void
  split?: boolean
}) {
  const { t } = useTranslation('conversations')
  const navigate = useNavigate()
  const me = useMe().data!.user.id
  const label = useWorkspaceLabel()
  const workspaces = useWorkspaces()
  const [directoryId, setDirectoryId] = useState(workspace.id)
  const directory = workspaces.find((entry) => entry.id === directoryId) ?? workspace
  const open = useOpenDirect(directory.id, true)
  const [picked, setPicked] = useState<string[]>([])
  const opener = useRef<HTMLElement | null>(null)
  const opened = useRef<string | null>(null)

  function start(userIds = picked) {
    open.mutate(
      userIds.filter((id) => id !== me),
      {
        onSuccess: (conversation) => {
          opened.current = conversation.id
          onClose()
        },
      },
    )
  }

  return (
    <Dialog open onOpenChange={(value) => (value ? null : onClose())}>
      <DialogContent
        className="w-120"
        onOpenAutoFocus={() => {
          if (document.activeElement instanceof HTMLElement) opener.current = document.activeElement
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          const id = opened.current
          if (id) {
            opened.current = null
            // Commit the new route before the list receives another keyboard event.
            void navigate(paths.messageThread(id, { split }), { flushSync: true })
          }
          const list =
            id && split ? document.querySelector<HTMLElement>('[data-messages-list]') : null
          const focusTarget = list ?? opener.current
          focusTarget?.focus()
        }}
      >
        <DialogHeader title={t('direct.title')} />
        <DialogBody className="grid gap-3">
          <p className="text-sm text-fg-muted">{t('direct.lead')}</p>
          {open.isError ? <FormAlert>{errorMessage(open.error)}</FormAlert> : null}
          {workspaces.length > 1 && (
            <Select
              aria-label={t('global.spaceFilter')}
              value={directory.id}
              onChange={(event) => {
                setDirectoryId(event.target.value)
                setPicked([])
              }}
            >
              {workspaces.map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {label(entry)}
                </option>
              ))}
            </Select>
          )}
          <WorkspaceScope workspace={directory}>
            <Recipients
              key={directory.id}
              selected={picked}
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
          </WorkspaceScope>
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

function Recipients({
  selected,
  onToggle,
}: {
  selected: string[]
  onToggle: (userId: string) => void
}) {
  const { t } = useTranslation('conversations')
  const people = usePeopleDirectory()
  return (
    <PeoplePicker people={people} selected={selected} label={t('direct.to')} onToggle={onToggle} />
  )
}
