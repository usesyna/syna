import { useCallback } from 'react'
import { useDatabaseContext } from './context'
import { valuesForFilter } from './model/filters'
import { newRowInGroup } from './model/groups'
import type { Row } from './model/types'
import { useViewControls } from './viewContext'

/** The template new rows of the open view start from: one deleted since counts as none. */
export function useDefaultTemplate(): string | undefined {
  const { database } = useDatabaseContext()
  const { config } = useViewControls()
  const chosen = config.default_template
  if (!chosen) return undefined
  return database.templates.find((template) => template.id === chosen)?.id
}

/**
 * Creates a row that belongs in the open view: a condition of the filter such
 * as "Status is Done" gives it that status, so it does not vanish once made.
 */
export function useNewRow() {
  const { database, actions, me, openRow, shownIn } = useDatabaseContext()
  const { config, spec } = useViewControls()
  const lane = spec.within
  const laneProp = lane && database.properties.find((prop) => prop.id === lane.property)
  const defaultTemplate = useDefaultTemplate()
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
        template_id: options.templateId ?? defaultTemplate ?? null,
      })
      if (row && options.open !== false) openRow(row, 'peek')
      return row
    },
    [
      config.filter,
      defaultTemplate,
      lane,
      laneProp,
      database.properties,
      me.id,
      shownIn,
      actions,
      openRow,
    ],
  )
}
