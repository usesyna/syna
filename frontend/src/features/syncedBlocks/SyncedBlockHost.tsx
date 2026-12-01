import { useBlockNoteEditor } from '@blocknote/react'
import { RefreshCw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLevels, useMe } from '@/api/hooks'
import { errorMessage } from '@/api/errors'
import { Skeleton } from '@/components/ui/Skeleton'
import { levelName } from '@/components/LevelTag'
import { Choice, PickerDialog, place } from '@/features/embeds/EmbedHost'
import { useHost } from '@/features/embeds/parts'
import type { PageEditor } from '@/features/pages/editor/schema'
import { useToast } from '@/lib/toast'
import { useCreateSyncedBlock, useSyncedBlockChoices } from './api'
import { requestSynced, setSyncedUi, useSyncedRequest } from './state'

/**
 * Does what the slash menu asked for a synced block: makes the original on this page and
 * opens it for writing, or opens the picker of the blocks this person can read.
 */
export function SyncedBlockHost() {
  const { t } = useTranslation('syncedBlocks')
  const editor = useBlockNoteEditor() as unknown as PageEditor
  const host = useHost()
  const notify = useToast()
  const asked = useSyncedRequest()
  const request = asked && asked.hostId === host.references?.pageId ? asked : null
  const create = useCreateSyncedBlock()
  const session = useMe().data?.user.id ?? ''
  const handled = useRef<typeof request>(null)

  useEffect(() => {
    if (!request || request.kind !== 'create' || handled.current === request) return
    handled.current = request
    requestSynced(null)
    const { anchorId, hostId } = request
    // The server shows it in the page, through the page's room: it opens for writing there.
    create.mutate(
      { pageId: hostId, anchorId },
      {
        onSuccess: ({ block, container_id }) =>
          setSyncedUi(
            { session, hostId, containerId: container_id, blockId: block.id },
            { draft: { title: '', lines: '', baseVersion: block.version } },
          ),
        onError: (error) =>
          notify({
            tone: 'error',
            title: t('slash.createFailed'),
            description: errorMessage(error),
          }),
      },
    )
  }, [request, create, notify, t, session])

  if (request?.kind !== 'pick') return null
  const close = () => requestSynced(null)
  return (
    <SyncedBlockPicker
      workspaceId={host.workspace?.id}
      onClose={close}
      onPick={(syncedBlockId) => {
        close()
        place(editor, request.anchorId, { type: 'syncedBlock', props: { syncedBlockId } })
      }}
    />
  )
}

export function SyncedBlockPicker({
  workspaceId,
  onClose,
  onPick,
}: {
  workspaceId: string | undefined
  onClose: () => void
  onPick: (id: string) => void
}) {
  const { t } = useTranslation('syncedBlocks')
  const { t: tCommon } = useTranslation('common')
  const { t: tPages } = useTranslation('pages')
  const [query, setQuery] = useState('')
  const [opened] = useState(Date.now)
  const choices = useSyncedBlockChoices(workspaceId, query.trim(), opened)
  const levels = useLevels(workspaceId)
  const level = (rank: number) => {
    const found = levels.data?.find((item) => item.rank === rank)
    return found ? levelName(found, tCommon) : null
  }
  const list = choices.data ?? []
  return (
    <PickerDialog
      title={t('picker.title')}
      lead={t('picker.lead')}
      query={query}
      onQuery={setQuery}
      onClose={onClose}
    >
      <div aria-live="polite">
        {choices.isPending ? (
          <Skeleton className="h-24" />
        ) : choices.isError ? (
          <p role="alert" className="px-2 py-6 text-center text-sm text-danger-text">
            {t('picker.failed')}
          </p>
        ) : list.length ? (
          list.map((choice) => (
            <Choice
              key={choice.id}
              icon={<RefreshCw aria-hidden />}
              label={choice.title || t('untitled')}
              hint={[choice.source.title || tPages('untitled'), level(choice.source.level_rank)]
                .filter(Boolean)
                .join(' · ')}
              onSelect={() => onPick(choice.id)}
            />
          ))
        ) : (
          <p className="px-2 py-6 text-center text-sm text-fg-subtle">
            {query.trim() ? t('picker.noMatch') : t('picker.none')}
          </p>
        )}
      </div>
      <p className="m-0 px-2 pt-2 text-xs text-fg-subtle">{t('picker.hint')}</p>
    </PickerDialog>
  )
}
