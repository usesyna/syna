import { useQueryClient } from '@tanstack/react-query'
import { Table2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Select } from '@/components/ui/Input'
import { databaseKeys, useDatabase, useRow } from '@/features/databases/api'
import { moveOf, rulesOf } from '@/features/databases/model/statusRules'
import { optionsOf } from '@/features/databases/model/types'
import { canEdit } from '@/features/pages/roles'
import { useToast } from '@/lib/toast'

/** The rows made from a message, as they are now: title and status, changed from here. */
export function MessageRows({ rowIds }: { rowIds: string[] }) {
  if (!rowIds.length) return null
  return (
    <ul className="mt-1.5 grid max-w-[34rem] gap-1">
      {rowIds.map((id) => (
        <LiveRow key={id} rowId={id} />
      ))}
    </ul>
  )
}

function LiveRow({ rowId }: { rowId: string }) {
  const { t } = useTranslation('conversations')
  const queryClient = useQueryClient()
  const notify = useToast()
  const row = useRow(rowId).data
  const database = useDatabase(row?.database_id).data
  const [saving, setSaving] = useState(false)
  // Not readable by this person, gone, or not here yet: nothing is said of it.
  if (!row || row.trashed_at || !database) return null
  const status =
    database.properties.find((prop) => prop.type === 'status') ??
    database.properties.find((prop) => prop.type === 'select')
  const value = status ? row.values[status.id] : undefined
  // A status with rules goes only where one leads this person.
  const ruled = rulesOf(status).length > 0
  const goes = (optionId: string | null) =>
    !status ||
    moveOf(status, [{ id: row.id, value }], { [row.id]: row.moves ?? [] }, optionId).allowed > 0

  async function change(next: string) {
    if (!row || !status) return
    setSaving(true)
    try {
      await unwrap(
        api.PATCH('/api/v1/database-rows/{row_id}', {
          params: { path: { row_id: row.id } },
          body: { base_version: row.version, values: { [status.id]: next || null } },
        }),
      )
    } catch (error) {
      notify({ tone: 'error', title: t('rows.changeFailed'), description: errorMessage(error) })
    } finally {
      for (const queryKey of [databaseKeys.all, ['tasks'], ['home'], ['inbox']]) {
        void queryClient.invalidateQueries({ queryKey })
      }
      setSaving(false)
    }
  }

  return (
    <li className="flex min-w-0 items-center gap-2 rounded-md border border-border bg-subtle px-2.5 py-1.5 text-sm">
      {row.icon || database.icon ? (
        <span aria-hidden>{row.icon || database.icon}</span>
      ) : (
        <Table2 aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
      )}
      <Link
        to={`/pages/${row.id}`}
        className="min-w-0 flex-1 truncate font-medium text-fg hover:underline focus-visible:shadow-focus focus-visible:outline-none"
      >
        {row.title || t('rows.untitled')}
      </Link>
      {status ? (
        <Select
          aria-label={t('rows.status', { name: status.name, title: row.title })}
          value={typeof value === 'string' ? value : ''}
          disabled={saving || !canEdit(database.role)}
          onChange={(event) => void change(event.target.value)}
          className="w-36 shrink-0 [&_select]:h-(--control-sm) [&_select]:text-sm"
        >
          <option value="" disabled={ruled && Boolean(value) && !goes(null)}>
            {t('rows.noStatus')}
          </option>
          {optionsOf(status).map((option) => (
            <option
              key={option.id}
              value={option.id}
              disabled={ruled && option.id !== value && !goes(option.id)}
            >
              {option.name}
            </option>
          ))}
        </Select>
      ) : null}
    </li>
  )
}
