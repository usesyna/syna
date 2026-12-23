import { useCallback } from 'react'
import { useDatabaseContext } from './context'
import { valuesForFilter } from './model/filters'
import { newRowInGroup } from './model/groups'
import type { Row } from './model/types'
import { useViewControls } from './viewContext'

/**
 * Creates a row that belongs in the open view: a condition of the filter such
 * as "Status is Done" gives it that status, so it does not vanish once made.
 */
export function useNewRow() {
  const { database, actions, me, openRow, shownIn } = useDatabaseContext()
  const { config, spec } = useViewControls()
  const lane = spec.within
  const laneProp = lane && database.properties.find((prop) => prop.id === lane.property)
  return useCallback(
    async (
      options: { templateId?: string; values?: Record<string, unknown>; open?: boolean } = {},
    ): Promise<Row | null> => {
      const values = {
        ...valuesForFilter(config.filter, database.properties, me.id, shownIn),
        ...(laneProp ? newRowInGroup(laneProp, lane.key) : {}),
        ...(options.values ?? {}),
      }
      const row = await actions.createRow({
        title: '',
        values,
        template_id: options.templateId ?? null,
      })
      if (row && options.open !== false) openRow(row, 'peek')
      return row
    },
    [config.filter, lane, laneProp, database.properties, me.id, shownIn, actions, openRow],
  )
}
