import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { Select } from '@/components/ui/Input'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useConnections } from '@/features/sources/api'
import { itemLabel } from './describe'
import { itemConditions } from './filters'
import type { MemoryFilters } from './filters'
import { MemoryList } from './MemoryList'
import type { MemoryListProps } from './MemoryList'
import { MoveImportsAction } from './MoveImportsAction'

export function SelectableMemoryList({
  projectId,
  filters,
  userId,
  selecting,
  onSelectingChange: setSelecting,
  ...list
}: MemoryListProps & {
  projectId: string
  filters: MemoryFilters
  userId?: string
  /** Held by the page: a change of filters keeps selecting, with a new selection. */
  selecting: boolean
  onSelectingChange: (selecting: boolean) => void
}) {
  const { t } = useTranslation('memories')
  const workspace = useCurrentWorkspace()
  const [mode, setMode] = useState('individual')
  const [ids, setIds] = useState<string[]>([])
  const connections = useConnections(selecting ? workspace.id : undefined).data ?? []
  const connection = connections.find((item) => item.id === mode)
  const selection =
    mode === 'individual'
      ? { item_ids: ids }
      : mode === 'matching'
        ? { filters: itemConditions(filters, userId) }
        : { connection_id: mode }
  const summary =
    mode === 'individual'
      ? t('move.selected', { count: ids.length })
      : mode === 'matching'
        ? t('move.matching')
        : t('move.fromConnection', { name: connection?.name })
  function endSelection() {
    setSelecting(false)
    setIds([])
    setMode('individual')
  }
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 px-4 pb-3 sm:px-8">
        {selecting ? (
          <>
            <Select
              aria-label={t('move.select')}
              value={mode}
              onChange={(event) => setMode(event.target.value)}
              className="max-w-full"
            >
              <option value="individual">{t('move.selected', { count: ids.length })}</option>
              {/* Search ranks the best matches, not every one: it cannot select a move. */}
              {filters.q?.trim() ? null : <option value="matching">{t('move.matching')}</option>}
              {connections.map((item) => (
                <option key={item.id} value={item.id}>
                  {t('move.fromConnection', { name: item.name })}
                </option>
              ))}
            </Select>
            <MoveImportsAction
              workspaceId={workspace.id}
              scope={{ projectId, selection }}
              summary={summary}
              disabled={mode === 'individual' && !ids.length}
              onMoved={endSelection}
            />
            <Button size="sm" variant="ghost" onClick={endSelection}>
              {t('move.cancelSelection')}
            </Button>
          </>
        ) : (
          <Button size="sm" onClick={() => setSelecting(true)}>
            {t('move.select')}
          </Button>
        )}
      </div>
      <MemoryList
        {...list}
        checkbox={
          selecting
            ? (item, index) => {
                // What a connection imported: items written through the ingest API stay.
                const imported =
                  item.kind === 'source' && item.source_type !== 'messaging' && item.connection_id
                if (!imported) return null
                const checked =
                  mode === 'individual'
                    ? ids.includes(item.id)
                    : mode === 'matching' || item.connection_id === mode
                return (
                  <Checkbox
                    aria-label={t('move.selectItem', {
                      name: itemLabel(item) || t('list.untitled'),
                    })}
                    title={
                      item.audience_id
                        ? t('move.errors.private')
                        : item.parent_id
                          ? t('move.errors.parent')
                          : undefined
                    }
                    data-index={index}
                    checked={checked}
                    disabled={mode !== 'individual' || Boolean(item.parent_id || item.audience_id)}
                    onCheckedChange={(on) =>
                      setIds((current) =>
                        on ? [...current, item.id] : current.filter((id) => id !== item.id),
                      )
                    }
                  />
                )
              }
            : undefined
        }
      />
    </>
  )
}
