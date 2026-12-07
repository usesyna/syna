import {
  keepPreviousData,
  queryOptions,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { memoryKeys } from '@/features/memories/api'
import { pageKeys } from '@/features/pages/api'
import { attachmentUrl } from '@/features/pages/page/upload'

/**
 * A file of the Files tab. `trash_with_page` is read as optional: an older server
 * leaves it out, and then an imported file is the one that goes with its page.
 */
export type ProjectFile = Omit<Schemas['ProjectFileOut'], 'trash_with_page'> & {
  trash_with_page?: boolean
}
export type FileDetail = Omit<Schemas['FileDetailOut'], 'trash_with_page'> & {
  trash_with_page?: boolean
}
export type FileBatch = Omit<Schemas['FileBatchOut'], 'files'> & { files: ProjectFile[] }
export type FilesSummary = Schemas['FilesSummary']
export type FileUploader = Schemas['FileUploader']
export type FileLens = Schemas['FileLens']
export type FileSort = Schemas['FileSort']
export type SortOrder = Schemas['SortOrder']
export type FileState = Schemas['FileState']
export type TypeGroup = Schemas['TypeGroup']
export type FileOrigin = Schemas['FileOrigin']

/** What the list, the batches and a batch's own files are filtered on. */
export interface FileQuery {
  q?: string
  lens?: FileLens
  type?: TypeGroup[]
  origin?: FileOrigin[]
  uploader?: string
  agent?: boolean
  state: FileState
}

/** Query keys of the Files tab: everything of a project starts with its prefix. */
export const fileLibraryKeys = {
  all: ['files', 'library'] as const,
  project: (projectId: string) => ['files', 'library', projectId] as const,
  summary: (projectId: string, origin: FileOrigin[] | undefined, state: FileState) =>
    ['files', 'library', projectId, 'summary', { origin, state }] as const,
  batches: (projectId: string, query: FileQuery) =>
    ['files', 'library', projectId, 'batches', query] as const,
  batch: (projectId: string, batchId: string, query: FileQuery) =>
    ['files', 'library', projectId, 'batch', batchId, query] as const,
  list: (projectId: string, query: FileQuery, sort: FileSort, order: SortOrder) =>
    ['files', 'library', projectId, 'list', { ...query, sort, order }] as const,
  detail: (projectId: string, fileId: string, state: FileState) =>
    ['files', 'library', projectId, 'detail', fileId, state] as const,
}

/** Whether a file goes to the trash and comes back only with the page it was imported into. */
export function trashesWithPage(file: Pick<ProjectFile, 'trash_with_page' | 'origin'>): boolean {
  return file.trash_with_page ?? file.origin === 'import'
}

/** Where the bytes of a file are read. */
export function fileContentUrl(file: Pick<ProjectFile, 'attachment_id'>): string {
  return attachmentUrl(file.attachment_id)
}

function params(query: FileQuery) {
  return {
    q: query.q || undefined,
    lens: query.lens,
    type: query.type?.length ? query.type : undefined,
    origin: query.origin?.length ? query.origin : undefined,
    uploader: query.uploader,
    agent: query.agent,
    state: query.state,
  }
}

/** Totals, how the files are used and the facets of the filters: the health strip. */
export function useFilesSummary(
  projectId: string,
  origin: FileOrigin[] | undefined,
  state: FileState,
) {
  return useQuery({
    queryKey: fileLibraryKeys.summary(projectId, origin, state),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/files/summary', {
          params: {
            path: { project_id: projectId },
            query: { origin: origin?.length ? origin : undefined, state },
          },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
  })
}

const BATCH_PAGE = 20

/** The upload batches, newest first: the ledger. Each carries its first 24 files. */
export function useFileBatches(projectId: string, query: FileQuery, enabled = true) {
  return useInfiniteQuery({
    queryKey: fileLibraryKeys.batches(projectId, query),
    queryFn: async ({ pageParam, signal }) => {
      const page = await unwrap(
        api.GET('/api/v1/projects/{project_id}/files/batches', {
          params: {
            path: { project_id: projectId },
            query: { ...params(query), cursor: pageParam ?? undefined, limit: BATCH_PAGE },
          },
          signal,
        }),
      )
      return page as { batches: FileBatch[]; next_cursor: string | null }
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    placeholderData: keepPreviousData,
    enabled,
  })
}

/** Every file of one batch, for a batch with more than the 24 it came with: all its pages. */
export function batchFilesQuery(projectId: string, batchId: string, query: FileQuery) {
  return queryOptions({
    queryKey: fileLibraryKeys.batch(projectId, batchId, query),
    queryFn: async ({ signal }) => {
      const files: ProjectFile[] = []
      let cursor: string | null = null
      do {
        const page: Schemas['ProjectFilePage'] = await unwrap(
          api.GET('/api/v1/projects/{project_id}/files', {
            params: {
              path: { project_id: projectId },
              query: {
                ...params(query),
                batch_id: batchId,
                sort: 'date',
                order: 'asc',
                cursor: cursor ?? undefined,
                limit: 200,
              },
            },
            signal,
          }),
        )
        files.push(...(page.files as ProjectFile[]))
        cursor = page.next_cursor
      } while (cursor)
      return files
    },
  })
}

export function useBatchFiles(
  projectId: string,
  batchId: string,
  query: FileQuery,
  enabled: boolean,
) {
  return useQuery({ ...batchFilesQuery(projectId, batchId, query), enabled })
}

const LIST_PAGE = 100

/** Every file matching the filters, sorted: the "All files" table and a search. */
export function useFileList(
  projectId: string,
  query: FileQuery,
  sort: FileSort,
  order: SortOrder,
  enabled = true,
) {
  return useInfiniteQuery({
    queryKey: fileLibraryKeys.list(projectId, query, sort, order),
    queryFn: async ({ pageParam, signal }) => {
      const page = await unwrap(
        api.GET('/api/v1/projects/{project_id}/files', {
          params: {
            path: { project_id: projectId },
            query: {
              ...params(query),
              sort,
              order,
              cursor: pageParam ?? undefined,
              limit: LIST_PAGE,
            },
          },
          signal,
        }),
      )
      return page as { files: ProjectFile[]; next_cursor: string | null }
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    placeholderData: keepPreviousData,
    enabled,
  })
}

/** One file with the pages the reader can open that show it. */
export function useFileDetail(
  projectId: string,
  fileId: string | null | undefined,
  state: FileState,
) {
  return useQuery({
    queryKey: fileLibraryKeys.detail(projectId, fileId ?? '', state),
    queryFn: async ({ signal }) =>
      (await unwrap(
        api.GET('/api/v1/projects/{project_id}/files/{file_id}', {
          params: { path: { project_id: projectId, file_id: fileId ?? '' }, query: { state } },
          signal,
        }),
      )) as FileDetail,
    enabled: Boolean(fileId),
    staleTime: 15_000,
  })
}

/** Everything that shows the files of a project, and the memory list where uploads live too. */
export function invalidateFiles(queryClient: QueryClient, projectId: string) {
  void queryClient.invalidateQueries({ queryKey: fileLibraryKeys.project(projectId) })
  void queryClient.invalidateQueries({ queryKey: memoryKeys.all })
}

/** The most files the server moves in one request, all or none. */
export const MAX_FILE_IDS = 200

/** Some turns went through before one failed: the ids done, and why the rest were not. */
export class PartlyDone extends Error {
  constructor(
    readonly done: string[],
    readonly reason: unknown,
  ) {
    super('Only some of the files were moved')
  }
}

/** Sends the ids in turns the server takes; returns the ids done. */
async function inTurns(ids: string[], send: (turn: string[]) => Promise<unknown>) {
  const done: string[] = []
  for (let start = 0; start < ids.length; start += MAX_FILE_IDS) {
    const turn = ids.slice(start, start + MAX_FILE_IDS)
    try {
      await send(turn)
    } catch (error) {
      throw done.length ? new PartlyDone(done, error) : error
    }
    done.push(...turn)
  }
  return done
}

/** What went through, and the error that stopped the rest. */
export function outcome(error: unknown): { done: string[]; reason: unknown } {
  return error instanceof PartlyDone
    ? { done: error.done, reason: error.reason }
    : { done: [], reason: error }
}

export function useRaiseFileLevel(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ fileId, rank }: { fileId: string; rank: number }) =>
      unwrap(
        api.PUT('/api/v1/projects/{project_id}/files/{file_id}/level', {
          params: { path: { project_id: projectId, file_id: fileId } },
          body: { level_rank: rank },
        }),
      ),
    onSuccess: () => invalidateFiles(queryClient, projectId),
  })
}

/** Moves files to the trash (editors), 200 at a time, each turn all or none. */
export function useTrashFiles(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (ids: string[]) =>
      inTurns(ids, (turn) =>
        unwrap(
          api.POST('/api/v1/projects/{project_id}/files/trash', {
            params: { path: { project_id: projectId } },
            body: { ids: turn },
          }),
        ),
      ),
    onSettled: () => invalidateFiles(queryClient, projectId),
  })
}

/** Takes files out of the trash (editors), 200 at a time: undo, and the Restore of the trash. */
export function useRestoreFiles(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (ids: string[]) =>
      inTurns(ids, (turn) =>
        unwrap(
          api.POST('/api/v1/projects/{project_id}/files/restore', {
            params: { path: { project_id: projectId } },
            body: { ids: turn },
          }),
        ),
      ),
    onSettled: () => invalidateFiles(queryClient, projectId),
  })
}

/** Adds a block showing the file at the end of a doc page, written through the page's room. */
export function useInsertFile(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ fileId, pageId }: { fileId: string; pageId: string }) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/files/{file_id}/insert', {
          params: { path: { project_id: projectId, file_id: fileId } },
          body: { page_id: pageId },
        }),
      ),
    onSuccess: (inserted) => {
      invalidateFiles(queryClient, projectId)
      // The page opened next shows the block, not the version it had before.
      void queryClient.invalidateQueries({ queryKey: pageKeys.page(inserted.page_id) })
    },
  })
}
