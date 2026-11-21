import { ApiError, api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

function pagePath(pageId: string) {
  return { path: { page_id: pageId } }
}

export function writingAvailability(pageId: string) {
  return unwrap(api.GET('/api/v1/pages/{page_id}/writing', { params: pagePath(pageId) }))
}

export function writingPageContent(pageId: string) {
  return unwrap(api.GET('/api/v1/pages/{page_id}/content', { params: pagePath(pageId) }))
}

export function readWritingAnswer(pageId: string, blockId: string) {
  return unwrap(
    api.GET('/api/v1/pages/{page_id}/writing-answers/{block_id}', {
      params: { path: { page_id: pageId, block_id: blockId } },
    }),
  )
}

export function proposeWriting(pageId: string, body: Schemas['WritingRequest']) {
  return unwrap(api.POST('/api/v1/pages/{page_id}/writing', { params: pagePath(pageId), body }))
}

export function askPage(pageId: string, body: Schemas['PageQuestion']) {
  return unwrap(api.POST('/api/v1/pages/{page_id}/question', { params: pagePath(pageId), body }))
}

export function checkWriting(pageId: string, body: Schemas['WritingContext']) {
  return unwrap(
    api.POST('/api/v1/pages/{page_id}/writing/check', { params: pagePath(pageId), body }),
  )
}

export type WritingError =
  'changed' | 'ceiling' | 'modelRequired' | 'tooLong' | 'failed' | 'offline'

export function writingError(error: unknown): WritingError {
  if (error instanceof ApiError) {
    if (error.code === 'page.writing_changed' || error.status === 404) return 'changed'
    if (error.code === 'page.writing_ceiling') return 'ceiling'
    if (error.code === 'page.writing_no_model') return 'modelRequired'
    if (error.code === 'page.writing_too_long') return 'tooLong'
  }
  return 'failed'
}
