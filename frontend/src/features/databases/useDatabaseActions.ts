import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query'
import type { MutationFilters } from '@tanstack/react-query'
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { typedIn } from '@/features/app/fieldTyping'
import { keepText, unreached } from '@/features/app/waiting'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { invalidatePages, pageKeys } from '@/features/pages/api'
import { useToast, useToastHandle } from '@/lib/toast'
import { historyOrder } from '@/lib/historyShortcut'
import {
  guardHistoryResponse,
  historyOwnerKey,
  rememberUndoReplay,
  undoReplayHeaders,
} from '@/lib/historyOwner'
import type { HistoryDirection } from '@/lib/historyShortcut'
import { bulkRestoreMessage } from './bulkRestore'
import {
  beginCellEdits,
  databaseKeys,
  fetchRow,
  insertRow,
  invalidateDatabase,
  invalidatePickerRows,
  invalidateRows,
  invalidateSubpageValues,
  invalidateTaskRows,
  localCellValue,
  mergeSpreadsheetRow,
  removeRows,
} from './api'
import type {
  Database,
  Layout,
  Property,
  Row,
  RowDetail,
  SelectOption,
  View,
  ViewConfig,
} from './model/types'
import { EDITABLE_TYPES, optionsOf } from './model/types'
import { clearRedoOffers, offerTime, offerUndo, settleOffer, takeOffer } from './undoOffer'
import type { ReplayAction } from './undoOffer'
import { moveOf, rulesOf, withoutRules } from './model/statusRules'
import { cellValue, sameCellValue } from './model/values'
import { fetchMoves } from './moves'
import { cellKey } from './model/spreadsheet'
import {
  databaseHistory,
  latestLocalRow,
  planHistory,
  queueHistory,
  queueRowWrites,
  remember,
  replayRevisions,
  writeHistoryCells,
} from './table/history'
import type { AppendedRow, HistoryChange, HistoryStep, SpreadsheetResult } from './table/history'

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

/** The rules of a status do not allow the change, for this row and person. */
function refusedMove(error: unknown): boolean {
  return isApiError(error) && Boolean(error.code?.startsWith('database_row.move_'))
}

/** The server refused the undo receipt of a row: unlike other conflicts, retrying cannot help. */
function refusedReceipt(error: unknown): boolean {
  return isApiError(error, 409) && error.code === 'database_row.history_changed'
}

/** Everything that changes a database: its page, schema, views and rows. */
export function useDatabaseActions(database: Database) {
  const { t } = useTranslation('databases')
  const queryClient = useQueryClient()
  const notify = useToast()
  const { show, dismiss } = useToastHandle()
  const id = database.id
  const { properties } = database
  const { mutateAsync: saveFilter } = useMutation({
    mutationKey: databaseKeys.filterSave(id),
    mutationFn: ({ viewId, body }: FilterSave) => patchView(viewId, body),
  })
  const workspaceId = database.workspace_id
  const history = databaseHistory(queryClient, id, workspaceId)

  return useMemo(() => {
    const dueProperties = properties.filter((prop) => prop.type === 'date' && !prop.deleted_at)
    const detailKey = databaseKeys.detail(id)
    const current = () => queryClient.getQueryData<Database>(detailKey)
    const setDetail = (change: (db: Database) => Database) =>
      queryClient.setQueryData<Database>(detailKey, (db) => (db ? change(db) : db))
    const failed = (title: string, description?: string) => (error: unknown) => {
      notify({ tone: 'error', title, description: description ?? errorMessage(error) })
      void invalidateDatabase(queryClient, id)
    }
    const ownsHistory = () => databaseHistory(queryClient, id, workspaceId) === history
    const historyConflict = () => notify({ tone: 'error', title: t('history.conflict') })
    const replayHeaders = () => undoReplayHeaders(queryClient, history.scope)
    const rememberReplay = (id: string | null | undefined) =>
      rememberUndoReplay(queryClient, history.scope, id)
    /** The toast button and the shortcut use the same one-shot restore. */
    const notifyUndo = (
      message: { title: string; description?: string },
      restore: ReplayAction,
    ) => {
      if (!ownsHistory()) return
      const active = historyOwnerKey(queryClient)
      const stillOwnsOffer = () => ownsHistory() && historyOwnerKey(queryClient) === active
      history.redo.length = 0
      clearRedoOffers(history.scope)
      const replay = (action: ReplayAction, direction: HistoryDirection) => () => {
        if (!stillOwnsOffer()) return
        const isCurrent = guardHistoryResponse(queryClient)
        history.pending = history.pending.then(async () => {
          if (!isCurrent()) return
          const next = await action()
          if (isCurrent() && typeof next === 'function') {
            const inverse = direction === 'undo' ? 'redo' : 'undo'
            offerUndo(history.scope, replay(next, inverse), () => {}, inverse)
            if (direction === 'redo') notify({ title: t('announce.redone') })
          }
        })
      }
      let used = false
      const run = () => {
        if (used || !stillOwnsOffer()) return
        used = true
        settleOffer(run)
        dismiss(toast)
        replay(restore, 'undo')()
      }
      const toast = show({
        ...message,
        action: { label: t('undo'), onClick: run },
        onDismiss: () => settleOffer(run),
      })
      offerUndo(history.scope, run, () => dismiss(toast))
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
      setDetail((db) => {
        const next = { ...db, ...body } as Database
        if (body.page_layout !== undefined) {
          next.page_layout_set = body.page_layout !== null
          next.page_layout = body.page_layout ?? db.page_layout_default.value
        }
        return next
      })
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
        // The pages of the rows say what they follow.
        if (body.page_layout !== undefined) {
          void queryClient.invalidateQueries({ queryKey: [...pageKeys.all, 'page'] })
        }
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
        if (view && !view.config.locked) {
          void updateView(view.id, {
            set_property_visibility: { property_id: prop.id, visible: true },
          })
        }
        void invalidateDatabase(queryClient, id)
        if (prop.type === 'sub_pages') {
          void invalidateSubpageValues(queryClient)
        } else if (prop.type === 'relation' || !EDITABLE_TYPES.has(prop.type)) {
          // Its cells have a value already.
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
        // The rules of a status stay as they are unless they are what changes.
        config:
          body.config && settled
            ? { ...('rules' in prop.config && { rules: prop.config.rules }), ...body.config }
            : prop.config,
        on_page: body.on_page ?? prop.on_page,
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
      const saved = await updateProperty(prop, {
        config: { ...withoutRules(prop.config), options },
      })
      if (!saved) return null
      const ids = new Map(
        optionsOf(saved).map((option) => [option.name.toLocaleLowerCase(), option.id]),
      )
      return { prop: saved, ids }
    }

    async function setOptions(prop: Property, options: SelectOption[]) {
      return updateProperty(prop, { config: { ...withoutRules(prop.config), options } })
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

    async function restoreProperty(prop: Property, undoToken: string) {
      if (!ownsHistory()) return
      const isCurrent = guardHistoryResponse(queryClient)
      try {
        const request = api.POST(
          '/api/v1/databases/{database_id}/properties/{property_id}/restore',
          {
            params: {
              path: { database_id: id, property_id: prop.id },
              query: { undo_token: undoToken },
              header: replayHeaders(),
            },
          },
        )
        const restored = await unwrap(request)
        const { response } = await request
        if (!isCurrent()) return
        setProperty(restored)
        void invalidateDatabase(queryClient, id)
        if (restored.type === 'sub_pages') void invalidateSubpageValues(queryClient)
        else void invalidateRows(queryClient, id)
        notify({ title: t('property.restored', { name: prop.name }) })
        const redoToken = response.headers.get('X-Undo-Token')
        rememberReplay(response.headers.get('X-Undo-Replay'))
        if (redoToken) return () => removeProperty(restored, redoToken)
      } catch (error) {
        if (!isCurrent()) return
        if (isApiError(error) && error.status < 500) historyConflict()
        else failed(t('errors.restoreProperty'))(error)
      }
    }

    async function removeProperty(
      prop: Property,
      undoToken?: string,
    ): Promise<ReplayAction | void> {
      if (!ownsHistory()) return
      const isCurrent = guardHistoryResponse(queryClient)
      const hide = () =>
        setDetail((db) => ({
          ...db,
          properties: db.properties.filter((item) => item.id !== prop.id),
        }))
      if (!undoToken) hide()
      try {
        const request = api.DELETE('/api/v1/databases/{database_id}/properties/{property_id}', {
          params: {
            path: { database_id: id, property_id: prop.id },
            query: { remember: true, undo_token: undoToken },
            header: undoToken ? replayHeaders() : undefined,
          },
        })
        await unwrap(request)
        const { response } = await request
        if (!isCurrent()) return
        if (undoToken) hide()
        void invalidateDatabase(queryClient, id)
        void invalidateRows(queryClient, id)
        const restoreToken = response.headers.get('X-Undo-Token')
        rememberReplay(response.headers.get('X-Undo-Replay'))
        if (restoreToken) return () => restoreProperty(prop, restoreToken)
      } catch (error) {
        if (!isCurrent()) return
        if (undoToken && isApiError(error) && error.status < 500) historyConflict()
        else failed(t('errors.deleteProperty'))(error)
      }
    }

    async function deleteProperty(prop: Property) {
      const isCurrent = guardHistoryResponse(queryClient)
      const restore = await removeProperty(prop)
      if (isCurrent() && restore)
        notifyUndo(
          {
            title: t('property.deleted', { name: prop.name }),
            description: t('property.deletedHelp'),
          },
          restore,
        )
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
      const isCurrent = guardHistoryResponse(queryClient)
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
      if (isCurrent() && outcome.applied) {
        setProperty(outcome.property)
        void invalidateDatabase(queryClient, id)
        void invalidateRows(queryClient, id)
        const undoId = outcome.undo_id
        if (undoId) {
          notifyUndo({ title: t('convert.applied', { name: prop.name }) }, () =>
            undoConversion(prop, undoId),
          )
        }
      }
      return outcome
    }

    async function undoConversion(prop: Property, undoId: string) {
      const isCurrent = guardHistoryResponse(queryClient)
      try {
        const restored = await unwrap(
          api.POST('/api/v1/databases/{database_id}/properties/{property_id}/undo-conversion', {
            params: { path: { database_id: id, property_id: prop.id } },
            body: { undo_id: undoId },
          }),
        )
        if (!isCurrent()) return
        setProperty(restored)
        void invalidateDatabase(queryClient, id)
        void invalidateRows(queryClient, id)
        notify({ title: t('convert.undone', { name: restored.name }) })
      } catch (error) {
        if (!isCurrent()) return
        failed(t('convert.undoFailed'))(error)
      }
    }

    // --- Views -----------------------------------------------------------------

    // The view of a block in a page is not among the database's views: it has its own entry.
    const findView = (viewId: string) =>
      current()?.views.find((view) => view.id === viewId) ??
      queryClient.getQueryData<View>(databaseKeys.blockView(viewId))
    const setView = (view: View, position?: number) =>
      view.page_id
        ? queryClient.setQueryData<View>(databaseKeys.blockView(view.id), (item) =>
            item && item.filter_revision > view.filter_revision ? item : view,
          )
        : setDetail((db) => ({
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
      const before = findView(viewId)
      if (
        before &&
        !savesFilter &&
        body.config?.show_empty_no_value === undefined &&
        body.config?.row_limit === undefined &&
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
        if (
          savesFilter ||
          body.repair_missing_properties ||
          // The server says which rows a color is for.
          body.config?.colors !== undefined ||
          body.config?.show_empty_no_value !== undefined ||
          body.config?.hide_empty_groups !== undefined
        ) {
          void invalidateRows(queryClient, id)
        } else if (view.layout === 'chart') {
          void queryClient.invalidateQueries({ queryKey: databaseKeys.charts(id) })
        }
        return view
      } catch (error) {
        if (before && body.config?.row_open) {
          const currentView = findView(viewId)
          if (currentView?.config.row_open === body.config.row_open) {
            setView({
              ...currentView,
              config: { ...currentView.config, row_open: before.config.row_open ?? 'center' },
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

    async function removeView(
      view: View,
      onRestored?: (view: View) => void,
      undoToken?: string,
    ): Promise<ReplayAction | void> {
      if (!ownsHistory()) return
      const isCurrent = guardHistoryResponse(queryClient)
      const hide = () =>
        setDetail((db) => ({ ...db, views: db.views.filter((item) => item.id !== view.id) }))
      if (!undoToken) hide()
      try {
        const request = api.DELETE('/api/v1/database-views/{view_id}', {
          params: {
            path: { view_id: view.id },
            query: { remember: true, undo_token: undoToken },
            header: undoToken ? replayHeaders() : undefined,
          },
        })
        await unwrap(request)
        const { response } = await request
        if (!isCurrent()) return
        if (undoToken) hide()
        const restoreToken = response.headers.get('X-Undo-Token')
        rememberReplay(response.headers.get('X-Undo-Replay'))
        if (restoreToken) return () => restoreView(view.id, restoreToken, onRestored)
      } catch (error) {
        if (!isCurrent()) return
        if (undoToken && isApiError(error) && error.status < 500) historyConflict()
        else failed(t('errors.deleteView'))(error)
      }
    }

    async function deleteView(view: View, onRestored?: (view: View) => void) {
      const isCurrent = guardHistoryResponse(queryClient)
      const restore = await removeView(view, onRestored)
      if (isCurrent() && restore)
        notifyUndo({ title: t('view.deleted', { name: view.name }) }, restore)
    }

    async function restoreView(
      viewId: string,
      undoToken: string,
      onRestored?: (view: View) => void,
    ): Promise<ReplayAction | void> {
      const isCurrent = guardHistoryResponse(queryClient)
      try {
        const request = api.POST('/api/v1/databases/{database_id}/views/{view_id}/restore', {
          params: {
            path: { database_id: id, view_id: viewId },
            query: { undo_token: undoToken },
            header: replayHeaders(),
          },
        })
        const view = await unwrap(request)
        const { response } = await request
        if (!isCurrent()) return
        const index = current()?.views.findIndex((item) => item.position > view.position) ?? -1
        setView(view, index === -1 ? Infinity : index)
        void invalidateDatabase(queryClient, id)
        onRestored?.(view)
        const redoToken = response.headers.get('X-Undo-Token')
        rememberReplay(response.headers.get('X-Undo-Replay'))
        if (redoToken) return () => removeView(view, onRestored, redoToken)
      } catch (error) {
        if (!isCurrent()) return
        if (isApiError(error) && error.status < 500) historyConflict()
        else failed(t('errors.saveView'))(error)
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

    async function writeCells(body: Schemas['SpreadsheetWrite'], refresh = true) {
      if (!ownsHistory()) return null
      const isCurrent = guardHistoryResponse(queryClient)
      try {
        const result = await unwrap<SpreadsheetResult>(
          api.POST('/api/v1/databases/{database_id}/rows/spreadsheet', {
            params: {
              path: { database_id: id },
              header: body.undo_tokens ? replayHeaders() : undefined,
            },
            body: { ...body, remember: true },
          }),
        )
        if (!isCurrent()) return null
        rememberReplay(result.undo_replay)
        for (const { row, previous_values } of result.updated) {
          if ('title' in previous_values) {
            void queryClient.invalidateQueries({ queryKey: pageKeys.page(row.id) })
            void queryClient.invalidateQueries({ queryKey: ['pages', 'children'] })
          }
          mergeSpreadsheetRow(queryClient, id, row, dueProperties)
        }
        for (const row of result.created) {
          queryClient.setQueryData(databaseKeys.row(row.id), row)
          insertRow(queryClient, id, row, null)
        }
        if (result.created.length) void invalidatePages(queryClient)
        return result
      } catch (error) {
        // In the app the words stay on the phone, to be read again in their row.
        if (unreached(error) && !body.undo_tokens)
          for (const { row_id, value, expected_value, sources } of body.cells)
            if (row_id && typeof value === 'string') {
              // One empty cell that was not filled from others is all of who wrote it.
              const alone = body.cells.length === 1 && !expected_value && !sources?.length
              const typed = typedIn(value) ?? (alone ? value : '')
              void keepText(row_id, { typed, whole: value }, false).catch(() => {})
            }
        const replayed = body.cells.some((cell) => cell.expected_history_revision)
        if (isCurrent() && refusedMove(error)) {
          notify({ tone: 'error', title: t('moves.refused'), description: errorMessage(error) })
          // Asking again would be refused again: a change to undo is let go of.
          return replayed
            ? { updated: [], created: [], skipped: body.cells.map((_, i) => i), refused: true }
            : null
        }
        if (isCurrent() && (isApiError(error, 404) || isApiError(error, 409)) && replayed)
          return { updated: [], created: [], skipped: body.cells.map((_, i) => i) }
        if (isCurrent())
          notify({ tone: 'error', title: t('errors.saveCell'), description: errorMessage(error) })
        return null
      } finally {
        if (isCurrent() && refresh) void invalidateRows(queryClient, id)
      }
    }

    function editCells(
      changes: HistoryChange[],
      {
        placement,
        onSkipped,
        skipUnchanged = true,
      }: {
        placement?: Schemas['SpreadsheetRowPlacement']
        onSkipped?: (result: { skipped: number[]; failed: boolean }) => void
        skipUnchanged?: boolean
      } = {},
    ) {
      const at = historyOrder()
      const ids = [...new Set(changes.map(({ row }) => row.id))]
      const isCurrent = guardHistoryResponse(queryClient)
      const optimistic = beginCellEdits(queryClient, id, changes, dueProperties)
      const saving = queueRowWrites(history, ids, async () => {
        try {
          if (!isCurrent()) return writeHistoryCells(writeCells, [])
          const edits = optimistic.snapshots
            .map((change) => ({ ...change, row: latestLocalRow(history, change.row) }))
            .filter(
              ({ row, prop, display }) =>
                !skipUnchanged ||
                placement?.row_id === row.id ||
                !sameCellValue(prop, cellValue(row, prop), display),
            )
          const result = await writeHistoryCells((body) => writeCells(body, false), edits, {
            placement,
          })
          if (isCurrent() && result.skipped.length) {
            if (onSkipped) onSkipped(result)
            else if (!result.failed)
              notify({
                tone: 'error',
                title: t('errors.saveCell'),
                description: t('spreadsheet.editConflict'),
              })
            const rejected = new Set(result.skipped.map((index) => edits[index]!.row.id))
            for (const rowId of rejected) {
              void fetchRow(rowId).then(
                (row) => {
                  if (isCurrent()) mergeSpreadsheetRow(queryClient, id, row, dueProperties)
                },
                (error: unknown) => {
                  if (isCurrent() && (isApiError(error, 403) || isApiError(error, 404))) {
                    removeRows(queryClient, id, [rowId])
                    void queryClient.invalidateQueries({ queryKey: databaseKeys.row(rowId) })
                  }
                },
              )
            }
          }
          return result
        } finally {
          optimistic.settle()
          if (isCurrent() && ids.length) {
            void invalidateRows(queryClient, id)
            void invalidateTaskRows(queryClient, ids)
            void invalidatePickerRows(queryClient, id)
            for (const rowId of ids) {
              const queryKey = databaseKeys.row(rowId)
              if (!queryClient.getQueryData(queryKey))
                void queryClient.invalidateQueries({ queryKey })
            }
          }
        }
      })
      queueHistory(history, at, saving)
      return saving
    }

    function editCell(
      row: Row,
      prop: Property,
      display: unknown,
      placement?: Schemas['DatabaseRowMove'],
    ) {
      return editCells([{ row, prop, display }], {
        placement: placement && { ...placement, row_id: row.id },
      })
    }

    function currentCellValue(row: Row, prop: Property) {
      return localCellValue(queryClient, latestLocalRow(history, row), prop)
    }

    async function restoreRows(
      trashedAt: Record<string, string>,
      tokens?: Record<string, string>,
    ): Promise<ReplayAction | void> {
      const isCurrent = guardHistoryResponse(queryClient)
      const ids = Object.keys(trashedAt)
      let restored = 0
      const redo: Record<string, string> = {}
      try {
        for (let start = 0; start < ids.length && isCurrent(); start += 500) {
          const batch = ids.slice(start, start + 500)
          if (batch.length === 1) {
            const rowId = batch[0]!
            const request = api.POST('/api/v1/database-rows/{row_id}/restore', {
              params: {
                path: { row_id: rowId },
                query: { expected_trashed_at: trashedAt[rowId], undo_token: tokens?.[rowId] },
                header: tokens ? replayHeaders() : undefined,
              },
            })
            await unwrap(request)
            const { response } = await request
            if (!isCurrent()) return
            const token = response.headers.get('X-Undo-Token')
            rememberReplay(response.headers.get('X-Undo-Replay'))
            if (token) redo[rowId] = token
          } else {
            const result = await unwrap(
              api.POST('/api/v1/databases/{database_id}/rows/bulk-restore', {
                params: { path: { database_id: id }, header: tokens ? replayHeaders() : undefined },
                body: {
                  row_ids: batch,
                  expected_trashed_at: Object.fromEntries(
                    batch.map((rowId) => [rowId, trashedAt[rowId]!]),
                  ),
                  undo_tokens:
                    tokens && Object.fromEntries(batch.map((rowId) => [rowId, tokens[rowId]!])),
                },
              }),
            )
            if (!isCurrent()) return
            rememberReplay(result.undo_replay)
            Object.assign(redo, result.undo_tokens)
          }
          restored += batch.length
        }
      } catch (error) {
        if (isCurrent()) {
          if (isApiError(error) && error.status < 500) historyConflict()
          else
            notify({
              tone: 'error',
              title: t('errors.restoreRows'),
              description: bulkRestoreMessage(error, t),
            })
        }
      } finally {
        if (isCurrent()) {
          void invalidateRows(queryClient, id)
          void invalidatePages(queryClient)
        }
      }
      if (!isCurrent()) return
      if (restored) notify({ title: t('rows.restored', { count: restored }) })
      if (Object.keys(redo).length)
        return async () => (await writeTrash(Object.keys(redo), redo)).undo
    }

    async function restoreAppendedRows(rows: AppendedRow[]) {
      const isCurrent = guardHistoryResponse(queryClient)
      const batch = rows.filter(
        (row): row is AppendedRow & { trashed_at: string } => row.trashed_at !== null,
      )
      const restored: Row[] = []
      const retry: AppendedRow[] = []
      try {
        const receipts = batch.filter((row) => row.restoreToken)
        if (batch.length > 1 && (receipts.length === 0 || receipts.length === batch.length)) {
          try {
            const result = await unwrap(
              api.POST('/api/v1/databases/{database_id}/rows/bulk-restore', {
                params: {
                  path: { database_id: id },
                  header: receipts.length ? replayHeaders() : undefined,
                },
                body: {
                  row_ids: batch.map((row) => row.id),
                  expected_trashed_at: Object.fromEntries(
                    batch.map((row) => [row.id, row.trashed_at]),
                  ),
                  undo_tokens: receipts.length
                    ? Object.fromEntries(receipts.map((row) => [row.id, row.restoreToken!]))
                    : undefined,
                },
              }),
            )
            if (!isCurrent()) return { restored, retry }
            rememberReplay(result.undo_replay)
            return {
              restored: batch.map((row) => ({ ...row, trashed_at: null, restoreToken: undefined })),
              retry,
            }
          } catch (error) {
            // A refused receipt may concern one row only: check the rows one by one.
            if (!isApiError(error, 404) && !(receipts.length && refusedReceipt(error))) {
              return { restored, retry: canRetryRestore(error) ? batch : [] }
            }
          }
        }
        // The bulk request was atomic. Check each row so a missing one cannot block its siblings.
        for (const row of batch) {
          if (!isCurrent()) break
          try {
            const request = api.POST('/api/v1/database-rows/{row_id}/restore', {
              params: {
                path: { row_id: row.id },
                query: { expected_trashed_at: row.trashed_at, undo_token: row.restoreToken },
                header: row.restoreToken ? replayHeaders() : undefined,
              },
            })
            const restoredRow = await unwrap(request)
            const { response } = await request
            if (!isCurrent()) break
            rememberReplay(response.headers.get('X-Undo-Replay'))
            restored.push(restoredRow)
          } catch (error) {
            // A refused receipt stays refused: retrying it would only block the redo.
            if (row.restoreToken && refusedReceipt(error)) continue
            if (canRetryRestore(error)) retry.push(row)
          }
        }
        return { restored, retry }
      } finally {
        if (isCurrent()) {
          void invalidateRows(queryClient, id)
          void invalidatePages(queryClient)
        }
      }
    }

    async function writeTrash(ids: string[], redo?: Record<string, string>) {
      const isCurrent = guardHistoryResponse(queryClient)
      const timestamps: Record<string, string> = {}
      const tokens: Record<string, string> = {}
      let ok = true
      try {
        for (let start = 0; start < ids.length && isCurrent(); start += 500) {
          const batch = ids.slice(start, start + 500)
          if (batch.length === 1) {
            const rowId = batch[0]!
            const request = api.DELETE('/api/v1/database-rows/{row_id}', {
              params: {
                path: { row_id: rowId },
                query: { remember: true, undo_token: redo?.[rowId] },
                header: redo ? replayHeaders() : undefined,
              },
            })
            await unwrap(request)
            const { response } = await request
            if (!isCurrent()) break
            rememberReplay(response.headers.get('X-Undo-Replay'))
            const timestamp = response.headers.get('X-Trashed-At')
            const token = response.headers.get('X-Undo-Token')
            if (timestamp) timestamps[rowId] = timestamp
            if (token) tokens[rowId] = token
          } else {
            const result = await unwrap(
              api.POST('/api/v1/databases/{database_id}/rows/bulk-trash', {
                params: { path: { database_id: id }, header: redo ? replayHeaders() : undefined },
                body: {
                  row_ids: batch,
                  remember: true,
                  undo_tokens:
                    redo && Object.fromEntries(batch.map((rowId) => [rowId, redo[rowId]!])),
                },
              }),
            )
            if (!isCurrent()) break
            rememberReplay(result.undo_replay)
            Object.assign(timestamps, result.trashed_at)
            Object.assign(tokens, result.undo_tokens)
          }
        }
      } catch (error) {
        ok = false
        if (isCurrent()) {
          void invalidateRows(queryClient, id)
          if (redo && isApiError(error) && error.status < 500) historyConflict()
          else if (isApiError(error, 404)) {
            notify({ title: t('rows.someGone'), description: t('rows.someGoneHelp') })
          } else {
            notify({
              tone: 'error',
              title: t('errors.trashRows'),
              description: errorMessage(error),
            })
          }
        }
      }
      if (!isCurrent()) return { ok: false, count: 0 }
      const trashed = Object.keys(timestamps)
      if (!trashed.length) return { ok, count: 0 }
      // A newly selected view may still be reading rows from before the delete committed.
      await queryClient.cancelQueries({ queryKey: databaseKeys.rows(id) })
      if (!isCurrent()) return { ok: false, count: 0 }
      removeRows(queryClient, id, trashed)
      void invalidateRows(queryClient, id)
      void invalidatePages(queryClient)
      const undo: ReplayAction = () =>
        restoreRows(timestamps, Object.keys(tokens).length ? tokens : undefined)
      return { ok, count: trashed.length, undo }
    }

    async function trashRows(rows: Row[]) {
      if (!ownsHistory()) return false
      const isCurrent = guardHistoryResponse(queryClient)
      const ids = rows.map((row) => row.id)
      if (ids.length) removeRows(queryClient, id, ids)
      await history.pending
      if (!isCurrent()) return false
      const { undo, ok, count } = await writeTrash(ids)
      if (isCurrent() && undo)
        notifyUndo(
          {
            title:
              rows.length === 1
                ? t('rows.trashedOne', { title: rows[0]!.title || t('untitled') })
                : t('rows.trashed', { count }),
            description: t('rows.trashedHelp'),
          },
          undo,
        )
      return ok
    }

    /** Joins the others into ``keep``; they go to the trash. Resolves once the server is done. */
    async function mergeRows(keep: Row, others: Row[]) {
      await history.pending
      await unwrap(
        api.POST('/api/v1/databases/{database_id}/rows/merge', {
          params: { path: { database_id: id } },
          body: { keep_id: keep.id, row_ids: others.map((row) => row.id) },
        }),
      )
      removeRows(
        queryClient,
        id,
        others.map((row) => row.id),
      )
      void invalidateRows(queryClient, id)
      void invalidatePages(queryClient)
      notify({
        title: t('merge.done', { title: keep.title || t('untitled') }),
        description: t('merge.doneHelp', { count: others.length }),
      })
    }

    async function undoAppendedRows(rows: AppendedRow[]) {
      const isCurrent = guardHistoryResponse(queryClient)
      const results = await Promise.allSettled(
        rows.map(async (row) => {
          const request = api.DELETE('/api/v1/database-rows/{row_id}', {
            params: {
              path: { row_id: row.id },
              query: {
                remember: true,
                expected_version: row.version,
                expected_updated_at: row.updated_at,
                expected_level_rank: row.level_rank,
                expected_position: row.position ?? undefined,
              },
            },
          })
          await unwrap(request)
          const { response } = await request
          return {
            trashedAt: response.headers.get('X-Trashed-At'),
            token: response.headers.get('X-Undo-Token'),
          }
        }),
      )
      if (!isCurrent()) return { trashed: [], retry: [] }
      const trashed = rows.flatMap((row, index) => {
        const result = results[index]
        return result?.status === 'fulfilled' && result.value.trashedAt
          ? [
              {
                ...row,
                trashed_at: result.value.trashedAt,
                restoreToken: result.value.token ?? undefined,
              },
            ]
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
          canRetryRestore(result.reason) &&
          !isApiError(result.reason, 409)
        )
      })
      return { trashed, retry }
    }

    /** Rows that the rules of a status keep where they are are left out, and counted. */
    async function bulkUpdate(rows: Row[], prop: Property, display: unknown) {
      const going = rulesOf(prop).length ? await ableToMove(rows, prop, display) : rows
      const stayed = rows.length - going.length
      const kept = stayed ? t('moves.stayed', { count: stayed }) : undefined
      if (!going.length) {
        notify({ tone: 'error', title: t('moves.refused'), description: kept })
        return
      }
      const result = await editCells(going.map((row) => ({ row, prop, display })))
      if (result.entries.length) {
        notify({
          title: t('rows.updated', {
            count: new Set(result.entries.map(({ row }) => row.id)).size,
          }),
          description: kept,
        })
      }
    }

    async function ableToMove(rows: Row[], prop: Property, display: unknown) {
      try {
        const ids = rows.map((row) => row.id)
        const moves = (await fetchMoves(queryClient, id, ids)).rows
        const to = typeof display === 'string' ? display : null
        return rows.filter((row) => {
          const { allowed, total } = moveOf(
            prop,
            [{ id: row.id, value: currentCellValue(row, prop) }],
            moves,
            to,
          )
          return allowed === total
        })
      } catch {
        // The server judges them all when it cannot say beforehand.
        return rows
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

    const moveCreatedRows = async (
      created: AppendedRow[],
      restore: boolean,
      isCurrent: () => boolean,
    ) => {
      const moved: AppendedRow[] = []
      const retry: AppendedRow[] = []
      const batchSize = restore ? 500 : 8
      for (let offset = 0; offset < created.length && isCurrent(); offset += batchSize) {
        const batch = created.slice(offset, offset + batchSize)
        if (restore) {
          const result = await restoreAppendedRows(batch)
          moved.push(...result.restored)
          retry.push(...result.retry)
        } else {
          const result = await undoAppendedRows(batch)
          moved.push(...result.trashed)
          retry.push(...result.retry)
        }
      }
      return { moved, retry }
    }

    async function replayHistory(
      direction: HistoryDirection,
      target?: HistoryStep,
      announce?: (message: string) => void,
    ) {
      if (history.busy || !ownsHistory()) return
      const isCurrent = guardHistoryResponse(queryClient)
      history.setBusy(true)
      const pending = history.pending
      let finish!: () => void
      history.replaying = new Promise<void>((resolve) => {
        finish = resolve
      })
      try {
        await pending
        if (!isCurrent()) return
        const reverting = direction === 'undo'
        const stack = reverting ? history.undo : history.redo
        const step = stack.at(-1)
        if (target && target !== step) return
        const offered = !target ? offerTime(history.scope, direction) : null
        if (offered !== null && (!step || offered > step.at)) {
          takeOffer(history.scope, direction)
          return
        }
        if (!step) return
        const ids = [...new Set(step.entries.map(({ row }) => row.id))]
        const reads = await Promise.allSettled(ids.map((rowId) => fetchRow(rowId)))
        const retryRows = new Set<string>()
        const currentRows = new Map<string, RowDetail>()
        reads.forEach((read, index) => {
          const rowId = ids[index]!
          if (read.status === 'fulfilled' && read.value.database_id === id)
            currentRows.set(rowId, read.value)
          else if (
            read.status === 'rejected' &&
            (!isApiError(read.reason) || read.reason.status >= 500)
          )
            retryRows.add(rowId)
        })
        if (!isCurrent()) return
        const changes = planHistory(step, currentRows, direction)
        const [
          { entries, revisions, failed, refused, placement, undoTokens },
          { moved: created, retry: retryCreated },
        ] = await Promise.all([
          writeHistoryCells(writeCells, changes, {
            placement: step.placement,
            undoTokens: step.undoTokens,
          }),
          moveCreatedRows(step.created ?? [], !reverting, isCurrent),
        ])
        if (!isCurrent()) return
        const retryCells = new Set(failed ? changes.map(({ row, prop }) => cellKey(row, prop)) : [])
        const retryEntries = step.entries.filter(
          ({ row, prop }) => retryRows.has(row.id) || retryCells.has(cellKey(row, prop)),
        )
        const skipped =
          step.entries.length -
          entries.length -
          retryEntries.length +
          (step.created?.length ?? 0) -
          created.length -
          retryCreated.length
        const index = stack.indexOf(step)
        if (index === -1) return
        const newest = index === stack.length - 1
        const confirmed = replayRevisions(
          stack.slice(0, index),
          step,
          entries,
          revisions,
          direction,
        )
        if (retryEntries.length || retryCreated.length) {
          step.entries = retryEntries
          step.created = retryCreated
          notify({ title: t('spreadsheet.historyRetry'), tone: 'error' })
        } else {
          stack.splice(index, 1)
          if (step.toast !== undefined) dismiss(step.toast)
        }
        if ((entries.length || created.length) && (!reverting || newest)) {
          remember(reverting ? history.redo : history.undo, {
            entries: reverting
              ? entries.map((entry) => ({ ...entry, before: entry.after, after: entry.before }))
              : entries,
            created,
            revisions: confirmed,
            undoTokens,
            placement: placement && confirmed.has(placement.row_id) ? placement : undefined,
            at: historyOrder(),
          })
        }
        if (skipped) {
          if (!refused) historyConflict()
          void invalidateRows(queryClient, id)
          for (const rowId of ids)
            void queryClient.invalidateQueries({ queryKey: databaseKeys.row(rowId) })
        } else if (entries.length || created.length) {
          const message = t(reverting ? 'announce.undone' : 'announce.redone')
          if (announce) announce(message)
          else notify({ title: message })
        }
      } finally {
        history.setBusy(false)
        history.replaying = undefined
        finish()
      }
    }

    function historyAction(direction: HistoryDirection) {
      const at =
        direction === 'undo'
          ? Math.max(
              history.pendingAt ?? 0,
              history.undo.at(-1)?.at ?? 0,
              offerTime(history.scope) ?? 0,
            )
          : Math.max(history.redo.at(-1)?.at ?? 0, offerTime(history.scope, direction) ?? 0)
      return at ? { at, run: () => void replayHistory(direction) } : null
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
      editCells,
      editCell,
      currentCellValue,
      replayHistory,
      historyAction,
      writeCells,
      trashRows,
      mergeRows,
      undoAppendedRows,
      restoreAppendedRows,
      bulkUpdate,
      duplicateRow,
      moveRow,
    }
  }, [id, workspaceId, properties, history, queryClient, notify, show, dismiss, t, saveFilter])
}

export type DatabaseActions = ReturnType<typeof useDatabaseActions>
