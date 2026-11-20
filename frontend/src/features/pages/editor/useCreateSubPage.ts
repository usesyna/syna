import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useCreatePage, usePage } from '../api'
import { pagePaths } from '../paths'
import { useReferences } from './references'
import type { PageEditor } from './schema'

/**
 * Where a mention goes once its page exists: at the cursor, or at the end of the block the
 * "/" menu was opened in when the cursor has moved on. A block that is gone takes nothing: the
 * page stays where it was made, under this one.
 */
export function insertMention(editor: PageEditor, anchorId: string, pageId: string): void {
  const content = [{ type: 'pageMention' as const, props: { pageId } }, ' ']
  if (editor.getTextCursorPosition().block.id === anchorId) {
    editor.insertInlineContent(content)
    return
  }
  const anchor = editor.getBlock(anchorId)
  if (anchor && Array.isArray(anchor.content)) {
    editor.updateBlock(anchor, { content: [...anchor.content, ...content] } as never)
  }
}

/** Takes the "/" the menu leaves behind out of the text before the cursor. */
export function dropSlash(editor: PageEditor): void {
  editor.transact((tr) => {
    const { from } = tr.selection
    if (from > 0 && tr.doc.textBetween(from - 1, from) === '/') tr.delete(from - 1, from)
  })
}

/**
 * The "/" menu's "Sub-page": makes a page under this one, at the level of this one (the
 * server never takes it lower), and puts a mention of it in the text. Opening it is one
 * click on the toast; the mention goes in as one step of the editor's history.
 */
export function useCreateSubPage(editor: PageEditor, pageId: string): () => void {
  const { t } = useTranslation('pages')
  const navigate = useNavigate()
  const notify = useToast()
  const references = useReferences()
  const host = usePage(pageId).data
  const { mutate } = useCreatePage(host?.project_id ?? '')
  const slug = references?.workspace.slug
  const remember = references?.remember

  return useCallback(() => {
    if (!host || !slug) return
    const anchorId = editor.getTextCursorPosition().block.id
    dropSlash(editor)
    // No level is sent: a page under another takes the level of its parent.
    mutate(
      { title: '', kind: 'doc', parent_id: host.id },
      {
        onSuccess: (created) => {
          remember?.(created.id, { title: t('untitled'), kind: 'page' })
          insertMention(editor, anchorId, created.id)
          notify({
            title: t('subPage.created'),
            action: {
              label: t('subPage.open'),
              onClick: () => void navigate(pagePaths.page(slug, '-', created.id)),
            },
          })
        },
        onError: (error) =>
          notify({
            tone: 'error',
            title: t('subPage.failed'),
            description: errorMessage(error),
          }),
      },
    )
  }, [editor, host, slug, remember, mutate, notify, navigate, t])
}
