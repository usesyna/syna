import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useMutationState,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { postForm } from '@/api/upload'

export type AtlassianImport = Schemas['AtlassianImportOut']
export type AtlassianImportSummary = Schemas['AtlassianImportSummary']
export type Start = Schemas['AtlassianStart']
export type Analysis = Schemas['AtlassianAnalysis']
export type Place = Schemas['AtlassianPlace']
/** What is said of a place; `open` is always there, as a place already chosen has it. */
export type PlaceChoice = NonNullable<Place['choice']>
export type Person = Schemas['AtlassianPerson']
export type Loss = Schemas['AtlassianLoss']
export type Reading = Required<Schemas['AtlassianReadingInput']>
export type Total = Schemas['AtlassianTotal']
export type Outcome = Schemas['AtlassianOutcomeOut']
export type OutcomeState = Outcome['state']
export type PeopleFilter = 'matched' | 'by_hand' | 'without_account' | 'inactive'
/** What is not named stays as it is. */
export type Choices = Partial<Schemas['AtlassianChoices']>
type State = Schemas['AtlassianImportState']

const PAGE = 50
const ROWS = 100

const keys = {
  list: (workspaceId: string) => ['atlassian-imports', 'workspace', workspaceId] as const,
  start: (workspaceId: string) => ['atlassian-imports', 'start', workspaceId] as const,
  one: (importId: string) => ['atlassian-imports', 'one', importId] as const,
  /** Under it, one for each language the reasons are read in. */
  said: (importId: string, language: string) => [...keys.one(importId), language] as const,
  people: (importId: string) => ['atlassian-imports', 'people', importId] as const,
  readers: (importId: string) => ['atlassian-imports', 'readers', importId] as const,
  report: (importId: string) => ['atlassian-imports', 'report', importId] as const,
  kept: (importId: string) => ['atlassian-imports', 'kept', importId] as const,
}

/** The server says why in the language of the screen: another language is another answer. */
const useLanguage = () => useTranslation().i18n.language

/** Where the document of parity is downloaded from. */
export const parityUrl = (importId: string) => `/api/v1/atlassian-imports/${importId}/parity`

/** Whether a job is working on it, and so worth asking about again. */
export function isWorking(state: State | undefined): boolean {
  return state === 'analyzing' || state === 'running' || state === 'removing'
}

export function useAtlassianImports(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: keys.list(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/atlassian-imports', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.some((row) => isWorking(row.state)) ? 3000 : false,
  })
}

/** How large an upload may be, and the backups the operator left on the server. */
export function useAtlassianStart(workspaceId: string) {
  return useQuery({
    queryKey: keys.start(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/atlassian-imports/start', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    // Somebody may be copying a file there while the page is open.
    staleTime: 0,
  })
}

export function useAtlassianImport(importId: string) {
  const language = useLanguage()
  return useQuery({
    queryKey: keys.said(importId, language),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/atlassian-imports/{import_id}', {
          params: { path: { import_id: importId } },
        }),
      ),
    refetchInterval: ({ state: { data } }) =>
      isWorking(data?.state) || data?.parity === 'making' ? 1500 : false,
  })
}

interface Upload {
  workspaceId: string
  file: File
  reading: Reading
  onProgress: (fraction: number) => void
  signal: AbortSignal
}

export function useUploadBackup() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ workspaceId, file, reading, onProgress, signal }: Upload) => {
      const body = new FormData()
      body.append('file', file, file.name)
      if (reading.timezone) body.append('timezone', reading.timezone)
      if (reading.nested_groups !== null)
        body.append('nested_groups', String(reading.nested_groups))
      return postForm<AtlassianImport>(
        `/api/v1/workspaces/${workspaceId}/atlassian-imports`,
        body,
        { onProgress, signal },
      )
    },
    onSuccess: (row) => refresh(queryClient, row),
  })
}

/** From a backup that is on the server, with the folder of its attachments when it is apart. */
export function useStartFromServer(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['AtlassianFromServer']) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/atlassian-imports/from-server', {
          params: { path: { workspace_id: workspaceId } },
          body,
        }),
      ),
    onSuccess: (row) => refresh(queryClient, row),
  })
}

function refresh(queryClient: QueryClient, row: AtlassianImport) {
  void queryClient.invalidateQueries({ queryKey: keys.one(row.id) })
  void queryClient.invalidateQueries({ queryKey: keys.list(row.workspace_id) })
}

/** A 409 means another tab changed it meanwhile: reading it again shows where it is. */
function useRefreshOnConflict(importId: string) {
  const queryClient = useQueryClient()
  return (error: unknown) => {
    if (isApiError(error, 409)) void queryClient.invalidateQueries({ queryKey: keys.one(importId) })
  }
}

const choosing = (importId: string) => ['atlassian-imports', 'choose', importId] as const

/** Who is who, and which spaces or projects: each choice is saved as it is made. */
export function useChoose(importId: string) {
  const queryClient = useQueryClient()
  const language = useLanguage()
  return useMutation({
    mutationKey: choosing(importId),
    // One after the other: the last answer is the one that counts.
    scope: { id: `atlassian-import-${importId}` },
    mutationFn: (choices: Choices) =>
      unwrap(
        api.PATCH('/api/v1/atlassian-imports/{import_id}', {
          params: { path: { import_id: importId } },
          body: choices as Schemas['AtlassianChoices'],
        }),
      ),
    onSuccess: (row, { people, places, groups, people_active }) => {
      const said = people_active !== undefined
      queryClient.setQueryData(keys.said(importId, language), row)
      if (groups || places || said)
        void queryClient.invalidateQueries({ queryKey: keys.readers(importId) })
      if (people || said) return queryClient.invalidateQueries({ queryKey: keys.people(importId) })
    },
    onError: useRefreshOnConflict(importId),
  })
}

/** The choices on their way: shown as made, on a server that takes its time. */
export function useChoicesOnTheirWay(importId: string): Choices {
  const sent = useMutationState({
    filters: { mutationKey: choosing(importId), status: 'pending' },
    select: (mutation) => mutation.state.variables as Choices,
  })
  return {
    people: Object.assign({}, ...sent.map((one) => one.people)) as Choices['people'],
    places: Object.assign({}, ...sent.map((one) => one.places)) as Choices['places'],
    groups: Object.assign({}, ...sent.map((one) => one.groups)) as Choices['groups'],
    people_active: sent.findLast((one) => one.people_active !== undefined)?.people_active,
  }
}

/** Reads the backup again, with dates or groups taken another way: the choices stay. */
export function useReadAgain(importId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Reading) =>
      unwrap(
        api.POST('/api/v1/atlassian-imports/{import_id}/read-again', {
          params: { path: { import_id: importId } },
          body,
        }),
      ),
    onSuccess: (row) => {
      refresh(queryClient, row)
      queryClient.removeQueries({ queryKey: keys.people(importId) })
      queryClient.removeQueries({ queryKey: keys.readers(importId) })
    },
    onError: useRefreshOnConflict(importId),
  })
}

/** Starts the import, or goes on with one that stopped. What is said with the button is saved
 * with it: what the admin accepts, and whether they want the document of parity. */
export function useConfirm(importId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (said: Pick<Choices, 'accept' | 'parity'> | void) => {
      const params = { path: { import_id: importId } }
      if (said) {
        await unwrap(
          api.PATCH('/api/v1/atlassian-imports/{import_id}', {
            params,
            body: said as Schemas['AtlassianChoices'],
          }),
        )
      }
      return unwrap(api.POST('/api/v1/atlassian-imports/{import_id}/confirm', { params }))
    },
    onSuccess: (row) => refresh(queryClient, row),
    onError: useRefreshOnConflict(importId),
  })
}

/** Makes the document of parity again, after it failed. */
export function useMakeParity(importId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/atlassian-imports/{import_id}/parity', {
          params: { path: { import_id: importId } },
        }),
      ),
    onSuccess: (row) => refresh(queryClient, row),
    onError: useRefreshOnConflict(importId),
  })
}

export function useCancel(importId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/atlassian-imports/{import_id}/cancel', {
          params: { path: { import_id: importId } },
        }),
      ),
    onSuccess: (row) => refresh(queryClient, row),
    onError: useRefreshOnConflict(importId),
  })
}

/** Takes out what an import brought in and nobody changed since; any admin may. */
export function useRemove(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (importId: string) =>
      unwrap(
        api.POST('/api/v1/atlassian-imports/{import_id}/remove', {
          params: { path: { import_id: importId } },
        }),
      ),
    onSettled: (_row, _error, importId) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.one(importId) }),
        queryClient.invalidateQueries({ queryKey: keys.list(workspaceId) }),
      ]),
  })
}

/** What removing it would leave, by kind: asked as the question is put. */
export function useKept(importId: string, enabled: boolean) {
  return useQuery({
    queryKey: keys.kept(importId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/atlassian-imports/{import_id}/changed-here', {
          params: { path: { import_id: importId } },
        }),
      ),
    enabled,
    staleTime: 0,
  })
}

/** A page after the other, by how many came before. */
const nextOffset = <Item>(last: { items: Item[]; total: number }, pages: { items: Item[] }[]) => {
  const seen = pages.reduce((sum, page) => sum + page.items.length, 0)
  return last.items.length && seen < last.total ? seen : undefined
}

export function usePeople(importId: string, q: string, only: PeopleFilter | undefined) {
  return useInfiniteQuery({
    queryKey: [...keys.people(importId), q, only],
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET('/api/v1/atlassian-imports/{import_id}/people', {
          params: {
            path: { import_id: importId },
            query: { q: q || undefined, only, limit: PAGE, offset: pageParam },
          },
          signal,
        }),
      ),
    initialPageParam: 0,
    getNextPageParam: nextOffset,
    placeholderData: keepPreviousData,
  })
}

/** Who will read a space or a project, with who of them has an account here. */
export function useReaders(importId: string, placeId: string, q: string) {
  return useInfiniteQuery({
    queryKey: [...keys.readers(importId), placeId, q],
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET('/api/v1/atlassian-imports/{import_id}/places/{place_id}/readers', {
          params: {
            path: { import_id: importId, place_id: placeId },
            query: { q: q || undefined, limit: PAGE, offset: pageParam },
          },
          signal,
        }),
      ),
    initialPageParam: 0,
    getNextPageParam: nextOffset,
    placeholderData: keepPreviousData,
  })
}

export interface ReportFilter {
  kind?: string
  state?: OutcomeState
  code?: string
  place?: string
  q?: string
}

/** The report counted by kind, state and reason: what its filters offer. */
export function useReportTotals(importId: string, enabled = true) {
  const language = useLanguage()
  return useQuery({
    queryKey: [...keys.report(importId), 'totals', language],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/atlassian-imports/{import_id}/report/totals', {
          params: { path: { import_id: importId } },
        }),
      ),
    enabled,
    staleTime: Infinity,
  })
}

export function useReport(importId: string, filter: ReportFilter) {
  return useInfiniteQuery({
    queryKey: [...keys.report(importId), 'rows', filter],
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET('/api/v1/atlassian-imports/{import_id}/report', {
          params: {
            path: { import_id: importId },
            query: { ...filter, after: pageParam, limit: ROWS },
          },
          signal,
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next ?? undefined,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
}
