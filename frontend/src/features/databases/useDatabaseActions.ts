import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query'
import type { MutationFilters } from '@tanstack/react-query'
import { useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { invalidatePages } from '@/features/pages/api'
import { useToast, useToastHandle } from '@/lib/toast'
import { bulkRestoreMessage, bulkRestoreRows } from './bulkRestore'
import {
  databaseKeys,
  insertRow,
  invalidateDatabase,
  invalidateRows,
  invalidateSubpageValues,
  patchRow,
  removeRows,
  writeRow,
} from './api'
import type { Database, Layout, Property, Row, SelectOption, View, ViewConfig } from './model/types'
import { optionsOf } from './model/types'
import { offerUndo, settleOffer } from './undoOffer'

type NewProperty = Schemas['DatabasePropertyCreate']
type ViewPatch = Omit<Schemas['DatabaseViewUpdate'], 'config'> & { config?: Partial<ViewConfig> }
type FilterSave = { viewId: string; body: ViewPatch }

function patchView(viewId: string, body: ViewPatch) {
  return unwrap(
    api.PATCH('/api/v1/database-views/{view_id}', {
      params: { path: { view_id: viewId } },
      body: body as Schemas['DatabaseViewUpdate'],
    }),
  )
}

function filterSaveOptions(databaseId: string, viewId: string): MutationFilters {
  return {
    mutationKey: databaseKeys.filterSave(databaseId),
    predicate: (mutation) =>
      (mutation.state.variables as FilterSave | undefined)?.viewId === viewId,
  }
}

export function useFilterSavePending(databaseId: string, viewId: string): boolean {
  return useIsMutating(filterSaveOptions(databaseId, viewId)) > 0
}

function canRetryRestore(error: unknown): boolean {
  return !isApiError(error) || [0, 408, 409, 429].includes(error.status) || error.status >= 500
}

/** Everything that changes a database: its page, schema, views and rows. */
export function useDatabaseActions(database: Database) {
  const { t } = useTranslation('databases')
  const queryClient = useQueryClient()
  const notify = useToast()
  const { show, dismiss } = useToastHandle()
  const id = database.id
  const { mutateAsync: saveFilter } = useMutation({
    mutationKey: databaseKeys.filterSave(id),
    mutationFn: ({ viewId, body }: FilterSave) => patchView(viewId, body),
  })
  // Rows already reported as out of reach, so that queued changes say it once.
  const gone = useRef(new Set<string>())

  return useMemo(() => {
    const detailKey = databaseKeys.detail(id)
    const current = () => queryClient.getQueryData<Database>(detailKey)
    const setDetail = (change: (db: Database) => Database) =>
      queryClient.setQueryData<Database>(detailKey, (db) => (db ? change(db) : db))
    const failed = (title: string, description?: string) => (error: unknown) => {
      notify({ tone: 'error', title, description: description ?? errorMessage(error) })
      void invalidateDatabase(queryClient, id)
    }
    /** A toast with Undo, which Cmd/Ctrl+Z in the table presses too while it is there. */
    const notifyUndo = (message: { title: string; description?: string }, restore: () => void) => {
      const toast = show({
        ...message,
        action: {
          label: t('undo'),
          onClick: () => {
            settleOffer(restore)
            restore()
          },
        },
      })
      offerUndo(id, restore, () => dismiss(toast))
    }
    const setProperty = (prop: Property) =>
      setDetail((db) => ({
        ...db,
        properties: db.properties.some((item) => item.id === prop.id)
          ? db.properties.map((item) => (item.id === prop.id ? prop : item))
          : [...db.properties, prop],
      }))

    // --- The database page -------------------------------------------------

    async function update(body: Schemas['DatabaseUpdate']) {
      setDetail((db) => ({ ...db, ...body }) as Database)
      try {
        const db = await unwrap(
          api.PATCH('/api/v1/databases/{database_id}', {
            params: { path: { database_id: id } },
            body,
          }),
        )
        queryClient.setQueryData(detailKey, db)
        if (body.task_settings) {
          for (const key of ['tasks', 'inbox', 'home'])
            void queryClient.invalidateQueries({ queryKey: [key] })
        }
        void invalidatePages(queryClient)
        if (db.parent_id && (body.title != null || body.icon !== undefined)) {
          void invalidateSubpageValues(queryClient)
        }
      } catch (error) {
        failed(t('errors.save'))(error)
      }
    }

    // --- Properties ----------------------------------------------------------

    async function addProperty(body: NewProperty, view?: View): Promise<Property | null> {
      try {
        const prop = await unwrap(
          api.POST('/api/v1/databases/{database_id}/properties', {
            params: { path: { database_id: id } },
            body,
          }),
        )
        setProperty(prop)
        if (view) {
          void updateView(view.id, {
            set_property_visibility: { property_id: prop.id, visible: true },
          })
        }
        void invalidateDatabase(queryClient, id)
        if (prop.type === 'sub_pages') {
          void invalidateSubpageValues(queryClient)
        } else if (prop.type === 'formula' || prop.type === 'rollup' || prop.type === 'relation') {
          void invalidateRows(queryClient, id)
        }
        return prop
      } catch (error) {
        failed(t('errors.addProperty'))(error)
        return null
      }
    }

    async function updateProperty(
      prop: Property,
      body: Schemas['DatabasePropertyUpdate'],
    ): Promise<Property | null> {
      // New options get their ids from the server: until then the property keeps its own.
      const settled = !(body.config as { options?: { id?: string }[] } | undefined)?.options?.some(
        (option) => !option.id,
      )
      setProperty({
        ...prop,
        name: body.name ?? prop.name,
        config: body.config && settled ? body.config : prop.config,
      })
      try {
        const saved = await unwrap(
          api.PATCH('/api/v1/databases/{database_id}/properties/{property_id}', {
            params: { path: { database_id: id, property_id: prop.id } },
            body,
          }),
        )
        setProperty(saved)
        if (body.config) void invalidateRows(queryClient, id)
        return saved
      } catch (error) {
        failed(t('errors.save'))(error)
        return null
      }
    }

    /** Adds options by name and answers with the property and the ids they got. */
    async function addOptions(
      prop: Property,
      names: string[],
    ): Promise<{ prop: Property; ids: Map<string, string> } | null> {
      const existing = optionsOf(prop)
      const colors = ['blue', 'green', 'yellow', 'orange', 'purple', 'pink', 'red', 'brown', 'gray']
      const fresh = names.filter(
        (name) =>
          !existing.some((option) => option.name.toLocaleLowerCase() === name.toLocaleLowerCase()),
      )
      const options = [
        ...existing,
        ...fresh.map((name, index) => ({
          name: name.replace(/,/g, ' ').trim(),
          color: colors[(existing.length + index) % colors.length]!,
        })),
      ]
      const saved = await updateProperty(prop, { config: { ...prop.config, options } })
      if (!saved) return null
      const ids = new Map(
        optionsOf(saved).map((option) => [option.name.toLocaleLowerCase(), option.id]),
      )
      return { prop: saved, ids }
    }

    async function setOptions(prop: Property, options: SelectOption[]) {
      return updateProperty(prop, { config: { ...prop.config, options } })
    }

    async function moveProperty(prop: Property, beforeId: string | null) {
      setDetail((db) => {
        const without = db.properties.filter((item) => item.id !== prop.id)
        const index = beforeId ? without.findIndex((item) => item.id === beforeId) : -1
        const properties =
          index === -1
            ? [...without, prop]
            : [...without.slice(0, index), prop, ...without.slice(index)]
        return { ...db, properties }
      })
      try {
        await unwrap(
          api.POST('/api/v1/databases/{database_id}/properties/{property_id}/move', {
            params: { path: { database_id: id, property_id: prop.id } },
            body: { before_id: beforeId },
          }),
        )
      } catch (error) {
        failed(t('errors.save'))(error)
      }
    }

    async function restoreProperty(prop: Property) {
      try {
        const restored = await unwrap(
          api.POST('/api/v1/databases/{database_id}/properties/{property_id}/restore', {
            params: { path: { database_id: id, property_id: prop.id } },
          }),
        )
        setProperty(restored)
        void invalidateDatabase(queryClient, id)
        if (restored.type === 'sub_pages') void invalidateSubpageValues(queryClient)
        else void invalidateRows(queryClient, id)
        notify({ title: t('property.restored', { name: prop.name }) })
      } catch (error) {
        failed(t('errors.restoreProperty'))(error)
      }
    }

    async function deleteProperty(prop: Property) {
      setDetail((db) => ({
        ...db,
        properties: db.properties.filter((item) => item.id !== prop.id),
      }))
      try {
        await unwrap(
          api.DELETE('/api/v1/databases/{database_id}/properties/{property_id}', {
            params: { path: { database_id: id, property_id: prop.id } },
          }),
        )
        void invalidateDatabase(queryClient, id)
        void invalidateRows(queryClient, id)
        notifyUndo(
          {
            title: t('property.deleted', { name: prop.name }),
            description: t('property.deletedHelp'),
          },
          () => void restoreProperty(prop),
        )
      } catch (error) {
        failed(t('errors.deleteProperty'))(error)
      }
    }

    async function convertProperty(
      prop: Property,
      type: Property['type'],
      config: Record<string, unknown>,
      dryRun: boolean,
      mapping?: Record<string, string[]>,
      previewToken?: string,
      confirmLoss?: boolean,
    ) {
      const outcome = await unwrap(
        api.POST('/api/v1/databases/{database_id}/properties/{property_id}/convert', {
          params: { path: { database_id: id, property_id: prop.id } },
          body: {
            type,
            config,
            dry_run: dryRun,
            mapping,
            preview_token: previewToken,
            confirm_loss: confirmLoss,
          },
        }),
      )
      if (outcome.applied) {
        setProperty(outcome.property)
        void invalidateDatabase(queryClient, id)
        void invalidateRows(queryClient, id)
        const undoId = outcome.undo_id
        if (undoId) {
          notifyUndo({ title: t('convert.applied', { name: prop.name }) }, () => {
            void undoConversion(prop, undoId)
          })
        }
      }
      return outcome
    }

    async function undoConversion(prop: Property, undoId: string) {
      try {
        const restored = await unwrap(
          api.POST('/api/v1/databases/{database_id}/properties/{property_id}/undo-conversion', {
            params: { path: { database_id: id, property_id: prop.id } },
            body: { undo_id: undoId },
          }),
        )
        setProperty(restored)
        void invalidateDatabase(queryClient, id)
        void invalidateRows(queryClient, id)
        notify({ title: t('convert.undone', { name: restored.name }) })
      } catch (error) {
        failed(t('convert.undoFailed'))(error)
      }
    }

    // --- Views -----------------------------------------------------------------

    const setView = (view: View, position?: number) =>
      setDetail((db) => ({
        ...db,
        views: db.views.some((item) => item.id === view.id)
          ? db.views.map((item) =>
              item.id === view.id && item.filter_revision <= view.filter_revision ? view : item,
            )
          : position === undefined
            ? db.views
            : [...db.views.slice(0, position), view, ...db.views.slice(position)],
      }))

    async function createView(
      name: string,
      layout: Layout,
      config: Partial<ViewConfig> = {},
    ): Promise<View | null> {
      try {
        const view = await unwrap(
          api.POST('/api/v1/databases/{database_id}/views', {
            params: { path: { database_id: id } },
            body: { name, layout, config: config as Record<string, unknown> },
          }),
        )
        setView(view, Infinity)
        return view
      } catch (error) {
        failed(t('errors.createView'))(error)
        return null
      }
    }

    async function duplicateView(sourceId: string, name: string): Promise<View | null> {
      try {
        const view = await unwrap(
          api.POST('/api/v1/database-views/{view_id}/duplicate', {
            params: { path: { view_id: sourceId } },
            body: { name },
          }),
        )
        setView(view, view.position)
        void invalidateDatabase(queryClient, id)
        return view
      } catch (error) {
        failed(t('errors.createView'))(error)
        return null
      }
    }

    const isFilterSavePending = (viewId: string) =>
      queryClient.isMutating(filterSaveOptions(id, viewId)) > 0

    async function updateView(viewId: string, body: ViewPatch): Promise<View | null> {
      const savesFilter = body.config?.filter !== undefined
      if (savesFilter && isFilterSavePending(viewId)) return null
      const before = current()?.views.find((view) => view.id === viewId)
      if (
        before &&
        !savesFilter &&
        // Chart queries calculate from the saved view, so publish its new config after saving.
        !body.config?.chart &&
        !body.repair_missing_properties &&
        !body.move_visible_property &&
        !body.set_property_visibility &&
        !body.set_property_width &&
        !body.set_property_wrap_limit
      ) {
        setView({
          ...before,
          name: body.name ?? before.name,
          layout: body.layout ?? before.layout,
          config: { ...before.config, ...(body.config ?? {}) },
        })
      }
      try {
        const view = await (savesFilter ? saveFilter({ viewId, body }) : patchView(viewId, body))
        setView(view)
        if (savesFilter || body.repair_missing_properties) {
          void invalidateRows(queryClient, id)
        } else if (view.layout === 'chart') {
          void queryClient.invalidateQueries({ queryKey: databaseKeys.charts(id) })
        }
        return view
      } catch (error) {
        if (before && body.config?.row_open) {
          const currentView = current()?.views.find((view) => view.id === viewId)
          if (currentView?.config.row_open === body.config.row_open) {
            setView({
              ...currentView,
              config: { ...currentView.config, row_open: before.config.row_open ?? 'side' },
            })
          }
        }
        const description =
          isApiError(error, 422) && error.code === 'database_view.detached_query_rules'
            ? t('errors.detachedQueryRules')
            : undefined
        failed(t('errors.saveView'), description)(error)
        return null
      }
    }

    async function moveView(viewId: string, beforeId: string | null) {
      setDetail((db) => {
        const view = db.views.find((item) => item.id === viewId)
        if (!view) return db
        const without = db.views.filter((item) => item.id !== viewId)
        const index = beforeId ? without.findIndex((item) => item.id === beforeId) : -1
        const views =
          index === -1
            ? [...without, view]
            : [...without.slice(0, index), view, ...without.slice(index)]
        return { ...db, views }
      })
      try {
        const views = await unwrap(
          api.POST('/api/v1/database-views/{view_id}/move', {
            params: { path: { view_id: viewId } },
            body: { before_id: beforeId },
          }),
        )
        setDetail((db) => ({ ...db, views }))
      } catch (error) {
        failed(t('errors.saveView'))(error)
      }
    }

    async function deleteView(view: View, onRestored?: (view: View) => void) {
      setDetail((db) => ({ ...db, views: db.views.filter((item) => item.id !== view.id) }))
      try {
        await unwrap(
          api.DELETE('/api/v1/database-views/{view_id}', {
            params: { path: { view_id: view.id } },
          }),
        )
        notifyUndo(
          { title: t('view.deleted', { name: view.name }) },
          () => void restoreView(view.id, onRestored),
        )
      } catch (error) {
        failed(t('errors.deleteView'))(error)
      }
    }

    async function restoreView(viewId: string, onRestored?: (view: View) => void) {
      try {
        const view = await unwrap(
          api.POST('/api/v1/databases/{database_id}/views/{view_id}/restore', {
            params: { path: { database_id: id, view_id: viewId } },
          }),
        )
        const index = current()?.views.findIndex((item) => item.position > view.position) ?? -1
        setView(view, index === -1 ? Infinity : index)
        void invalidateDatabase(queryClient, id)
        onRestored?.(view)
      } catch (error) {
        failed(t('errors.saveView'))(error)
      }
    }

    // --- Rows --------------------------------------------------------------------

    async function createRow(
      body: Schemas['DatabaseRowCreate'],
      options: { beforeId?: string | null } = {},
    ): Promise<Row | null> {
      try {
        const row = await unwrap(
          api.POST('/api/v1/databases/{database_id}/rows', {
            params: { path: { database_id: id } },
            body: { ...body, before_id: options.beforeId ?? body.before_id ?? null },
          }),
        )
        queryClient.setQueryData(databaseKeys.row(row.id), row)
        insertRow(queryClient, id, row, options.beforeId ?? null)
        void invalidatePages(queryClient)
        return row
      } catch (error) {
        notify({ tone: 'error', title: t('errors.createRow'), description: errorMessage(error) })
        return null
      }
    }

    async function writeCells(body: Schemas['SpreadsheetWrite']) {
      try {
        const result = await unwrap(
          api.POST('/api/v1/databases/{database_id}/rows/spreadsheet', {
            params: { path: { database_id: id } },
            body,
          }),
        )
        for (const { row } of result.updated) {
          patchRow(queryClient, id, row.id, () => row)
          queryClient.setQueryData(databaseKeys.row(row.id), row)
        }
        for (const row of result.created) {
          queryClient.setQueryData(databaseKeys.row(row.id), row)
          insertRow(queryClient, id, row, null)
        }
        if (result.created.length) void invalidatePages(queryClient)
        return result
      } catch (error) {
        notify({ tone: 'error', title: t('errors.saveCell'), description: errorMessage(error) })
        return null
      } finally {
        void invalidateRows(queryClient, id)
      }
    }

    function updateRow(
      row: Row,
      write: { values?: Record<string, unknown>; title?: string; icon?: string | null },
      display?: { values?: Record<string, unknown>; title?: string; icon?: string | null },
      baseVersion?: number,
    ) {
      const saving = writeRow(queryClient, id, row.id, write, display, baseVersion)
      return saving.catch((error: unknown) => {
        if (isApiError(error, 404)) {
          if (!gone.current.has(row.id)) {
            gone.current.add(row.id)
            notify({
              title: t('rows.gone', { title: row.title || t('untitled') }),
              description: t('rows.goneHelp'),
            })
          }
          return null
        }
        notify({ tone: 'error', title: t('errors.saveCell'), description: errorMessage(error) })
        return null
      })
    }

    async function restoreRows(rows: Row[]) {
      // Together when there are several: all of them come back, or none and we say why.
      let failure: unknown = null
      if (rows.length > 1) {
        try {
          await bulkRestoreRows(
            id,
            rows.map((row) => row.id),
          )
        } catch (error) {
          failure = error
        }
      } else {
        const results = await Promise.allSettled(
          rows.map((row) =>
            unwrap(
              api.POST('/api/v1/database-rows/{row_id}/restore', {
                params: { path: { row_id: row.id } },
              }),
            ),
          ),
        )
        failure = results.find((result) => result.status === 'rejected')?.reason ?? null
      }
      void invalidateRows(queryClient, id)
      void invalidatePages(queryClient)
      if (failure) {
        notify({
          tone: 'error',
          title: t('errors.restoreRows'),
          description: rows.length > 1 ? bulkRestoreMessage(failure, t) : errorMessage(failure),
        })
      } else {
        notify({ title: t('rows.restored', { count: rows.length }) })
      }
    }

    async function restoreAppendedRows(rows: Row[]) {
      const batch = rows.filter(
        (row): row is Row & { trashed_at: string } => row.trashed_at !== null,
      )
      const restored: Row[] = []
      const retry: Row[] = []
      try {
        if (batch.length > 1) {
          try {
            await bulkRestoreRows(
              id,
              batch.map((row) => row.id),
              Object.fromEntries(batch.map((row) => [row.id, row.trashed_at])),
            )
            return { restored: batch.map((row) => ({ ...row, trashed_at: null })), retry }
          } catch (error) {
            if (!isApiError(error, 404)) {
              return { restored, retry: canRetryRestore(error) ? batch : [] }
            }
          }
        }
        // The bulk request was atomic. Check each row so a missing one cannot block its siblings.
        for (const row of batch) {
          try {
            restored.push(
              await unwrap(
                api.POST('/api/v1/database-rows/{row_id}/restore', {
                  params: {
                    path: { row_id: row.id },
                    query: { expected_trashed_at: row.trashed_at },
                  },
                }),
              ),
            )
          } catch (error) {
            if (canRetryRestore(error)) retry.push(row)
          }
        }
        return { restored, retry }
      } finally {
        void invalidateRows(queryClient, id)
        void invalidatePages(queryClient)
      }
    }

    async function trashRows(rows: Row[], quiet = false) {
      if (!rows.length) return true
      const ids = rows.map((row) => row.id)
      removeRows(queryClient, id, ids)
      try {
        if (ids.length === 1) {
          await unwrap(
            api.DELETE('/api/v1/database-rows/{row_id}', { params: { path: { row_id: ids[0]! } } }),
          )
        } else {
          for (let start = 0; start < ids.length; start += 500) {
            await unwrap(
              api.POST('/api/v1/databases/{database_id}/rows/bulk-trash', {
                params: { path: { database_id: id } },
                body: { row_ids: ids.slice(start, start + 500) },
              }),
            )
          }
        }
        void invalidatePages(queryClient)
        if (quiet) return true
        notifyUndo(
          {
            title:
              rows.length === 1
                ? t('rows.trashedOne', { title: rows[0]!.title || t('untitled') })
                : t('rows.trashed', { count: rows.length }),
            description: t('rows.trashedHelp'),
          },
          () => void restoreRows(rows),
        )
        return true
      } catch (error) {
        void invalidateRows(queryClient, id)
        if (isApiError(error, 404)) {
          notify({ title: t('rows.someGone'), description: t('rows.someGoneHelp') })
        } else {
          notify({ tone: 'error', title: t('errors.trashRows'), description: errorMessage(error) })
        }
        return false
      }
    }

    async function undoAppendedRows(rows: Row[]) {
      const results = await Promise.allSettled(
        rows.map(async (row) => {
          const request = api.DELETE('/api/v1/database-rows/{row_id}', {
            params: {
              path: { row_id: row.id },
              query: {
                expected_version: row.version,
                expected_updated_at: row.updated_at,
                expected_level_rank: row.level_rank,
                expected_position: row.position ?? undefined,
              },
            },
          })
          await unwrap(request)
          const { response } = await request
          return response.headers.get('X-Trashed-At')
        }),
      )
      const trashed = rows.flatMap((row, index) => {
        const result = results[index]
        return result?.status === 'fulfilled' && result.value
          ? [{ ...row, trashed_at: result.value }]
          : []
      })
      if (trashed.length) {
        removeRows(
          queryClient,
          id,
          trashed.map((row) => row.id),
        )
        void invalidatePages(queryClient)
      }
      void invalidateRows(queryClient, id)
      const retry = rows.filter((_, index) => {
        const result = results[index]
        return (
          result?.status === 'rejected' &&
          !isApiError(result.reason, 404) &&
          !isApiError(result.reason, 409)
        )
      })
      return { trashed, retry }
    }

    async function bulkUpdate(rows: Row[], values: Record<string, unknown>, display = values) {
      const ids = rows.map((row) => row.id)
      // Shown at once; the server answers for all of them together.
      for (const row of rows) {
        patchRow(queryClient, id, row.id, (item) => ({
          ...item,
          values: { ...item.values, ...display },
        }))
      }
      try {
        for (let start = 0; start < ids.length; start += 500) {
          await unwrap(
            api.POST('/api/v1/databases/{database_id}/rows/bulk-update', {
              params: { path: { database_id: id } },
              body: { row_ids: ids.slice(start, start + 500), values },
            }),
          )
        }
        void invalidateRows(queryClient, id)
        notify({ title: t('rows.updated', { count: rows.length }) })
      } catch (error) {
        void invalidateRows(queryClient, id)
        if (isApiError(error, 404)) {
          notify({ title: t('rows.someGone'), description: t('rows.someGoneHelp') })
          return
        }
        notify({ tone: 'error', title: t('errors.saveCell'), description: errorMessage(error) })
      }
    }

    async function duplicateRow(row: Row) {
      try {
        const copy = await unwrap(
          api.POST('/api/v1/database-rows/{row_id}/duplicate', {
            params: { path: { row_id: row.id } },
          }),
        )
        insertRow(queryClient, id, copy, null)
        void invalidateRows(queryClient, id)
        return copy
      } catch (error) {
        void invalidateRows(queryClient, id)
        if (isApiError(error, 409) || isApiError(error, 404)) {
          notify({ title: t('rows.duplicateChanged'), description: t('rows.duplicateChangedHelp') })
          return null
        }
        notify({ tone: 'error', title: t('errors.createRow'), description: errorMessage(error) })
        return null
      }
    }

    async function moveRow(row: Row, place: { beforeId?: string | null; afterId?: string | null }) {
      try {
        await unwrap(
          api.POST('/api/v1/database-rows/{row_id}/move', {
            params: { path: { row_id: row.id } },
            body: { before_id: place.beforeId ?? null, after_id: place.afterId ?? null },
          }),
        )
      } catch (error) {
        void invalidateRows(queryClient, id)
        if (isApiError(error, 404)) {
          removeRows(queryClient, id, [row.id])
          notify({
            title: t('rows.gone', { title: row.title || t('untitled') }),
            description: t('rows.goneHelp'),
          })
          return
        }
        notify({ tone: 'error', title: t('errors.moveRow'), description: errorMessage(error) })
      }
    }

    return {
      update,
      addProperty,
      updateProperty,
      addOptions,
      setOptions,
      moveProperty,
      deleteProperty,
      restoreProperty,
      convertProperty,
      createView,
      updateView,
      moveView,
      deleteView,
      duplicateView,
      isFilterSavePending,
      createRow,
      updateRow,
      writeCells,
      trashRows,
      undoAppendedRows,
      restoreRows,
      restoreAppendedRows,
      bulkUpdate,
      duplicateRow,
      moveRow,
    }
  }, [id, queryClient, notify, show, dismiss, t, saveFilter])
}

export type DatabaseActions = ReturnType<typeof useDatabaseActions>
