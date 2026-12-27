import { filterSuggestionItems } from '@blocknote/core'
import { withCollaboration } from '@blocknote/core/yjs'
import { useQueryClient } from '@tanstack/react-query'
import { MessageCircle, Sparkles } from 'lucide-react'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/mantine/style.css'
import {
  PortalElementOverride,
  SuggestionMenuController,
  useCreateBlockNote,
} from '@blocknote/react'
import { useCallback, useEffect, useLayoutEffect, useState, useSyncExternalStore } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { identityFor } from '@/components/ui/Avatar'
import { CommentsInEditor } from '@/features/comments/CommentsInEditor'
import { LivingBlockHost } from '@/features/automations/living/LivingBlockHost'
import { EmbedHost } from '@/features/embeds/EmbedHost'
import { WhiteboardOverlay } from '@/features/embeds/WhiteboardOverlay'
import { projectActivityEdited } from '@/features/projects/activityEvents'
import { useSyncedBlocksEnabled } from '@/features/syncedBlocks/api'
import { useFindSnippets } from '@/features/snippets/api'
import { snippetSlashItems } from '@/features/snippets/slash'
import { syncedBlockSlashItems } from '@/features/syncedBlocks/slash'
import { SyncedBlockHost } from '@/features/syncedBlocks/SyncedBlockHost'
import { pageKeys } from '../api'
import type { PageOut } from '../api'
import { watchSync } from '../page/watchSync'
import './editor.css'
import { EditorColorScheme } from './EditorColorScheme'
import { BlockSideMenu } from './BlockMenu'
import { hasPageContent } from './blocks'
import { getSession, holdSession } from './realtimeSession'
import type { RealtimeSession } from './realtimeSession'
import { ReferenceMenu } from './ReferenceMenu'
import { SelectionToolbar } from './SelectionToolbar'
import { ColumnsInEditor, pageDropCursor } from './columns'
import { dictionaryFor } from './dictionary'
import { pasteInPage } from './pastedChecks'
import { usePastedBlockViews } from './pastedViews'
import { pageExtensions, pageSchema } from './schema'
import type { PageEditor } from './schema'
import { SlashMenu } from './SlashMenu'
import { slashMenuItems, suggestionMenus } from './suggestionMenus'
import { editorTheme } from './theme'
import type { CollaborativeEditorProps, PagePerson } from './types'
import { collaborativeUndo } from './undo'
import { useCreateSubPage } from './useCreateSubPage'
import { useKeptTyping } from './useKeptTyping'
import { useWritingControls, WritingTools } from './WritingTools'
import { PAGE_FRAGMENT } from './writingEditor'

const EXTENSIONS = [...pageExtensions, collaborativeUndo()]

interface AwarenessUser {
  id?: string
  name?: string
  canEdit?: boolean
}

// Toolbars and panels float above the sheet, so it never clips them. The side
// menu and table handles stay in the editor, beside the blocks they act on.
const FLOATING_ON_BODY = {
  formattingToolbar: 'body',
  linkToolbar: 'body',
  filePanel: 'body',
  emojiPicker: 'body',
}

/** The identity colour of a person as a concrete value, for the cursors drawn by the editor. */
function cursorColor(name: string): string {
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue(`--identity-${identityFor(name)}`)
    .trim()
  return value || 'currentColor'
}

type View = NonNullable<PageEditor['prosemirrorView']>

/**
 * Writes text as if typed, one character at a time, so the editor's shortcuts apply: "# " starts
 * a heading, "- " a list, as they would have had the text been ready for the keys.
 */
function typeInto(view: View | undefined, text: string) {
  if (!view) return
  for (const character of text.replace(/\r\n?/g, '\n')) {
    if (character === '\n') {
      const handled = view.someProp('handleKeyDown', (handle) =>
        handle(view, new KeyboardEvent('keydown', { key: 'Enter' })),
      )
      if (!handled) {
        const tr = view.state.tr.deleteSelection()
        view.dispatch(tr.split(tr.selection.from))
      }
      continue
    }
    const { from, to } = view.state.selection
    const handled = view.someProp('handleTextInput', (handle) =>
      handle(view, from, to, character, () => view.state.tr.insertText(character, from, to)),
    )
    if (!handled) view.dispatch(view.state.tr.insertText(character, from, to))
  }
}

type LoadingEditorProps = CollaborativeEditorProps & { fallback?: ReactNode }

/** The page editor, bound to the shared document of the page through the realtime endpoint. */
export default function CollaborativeEditor(props: LoadingEditorProps) {
  const { pageId } = props
  const subscribe = useCallback((listener: () => void) => holdSession(pageId, listener), [pageId])
  const session = useSyncExternalStore(subscribe, () => getSession(pageId))
  return <BoundEditor key={`${pageId}:${session.doc.clientID}`} session={session} {...props} />
}

function BoundEditor({
  session,
  fallback,
  offlineUpdates,
  pageId,
  openTemplates,
  writing,
  user,
  canEdit: roleCanEdit,
  editable,
  onWriteCapability,
  onStatus,
  onPeople,
  controlsRef,
  onReady,
  onContentChange,
  uploadFile,
}: LoadingEditorProps & { session: RealtimeSession }) {
  const queryClient = useQueryClient()
  const { i18n } = useTranslation('pages')
  const language = (i18n.resolvedLanguage ?? i18n.language)?.split('-')[0] === 'it' ? 'it' : 'en'
  const { doc, provider } = session
  const [ready, setReady] = useState(() => provider.synced)
  useLayoutEffect(() => {
    // The empty local document is replaced during the first sync. Keep it out of reach until then.
    const synced = (complete: boolean) => {
      if (complete) setReady(true)
    }
    provider.on('sync', synced)
    // A reused socket can finish syncing between render and this subscription.
    synced(provider.synced)
    return () => provider.off('sync', synced)
  }, [provider])
  const writable = useSyncExternalStore(session.subscribeWrite, session.writable)
  const canEdit = roleCanEdit && writable
  useEffect(() => onWriteCapability(writable), [writable, onWriteCapability])
  const color = cursorColor(user.name)

  const editor = useCreateBlockNote(
    withCollaboration({
      schema: pageSchema,
      extensions: EXTENSIONS,
      dictionary: dictionaryFor(language, i18n.getFixedT(language, 'pages')),
      dropCursor: pageDropCursor,
      pasteHandler: pasteInPage,
      uploadFile,
      collaboration: {
        provider,
        fragment: doc.getXmlFragment(PAGE_FRAGMENT),
        user: { id: user.id, name: user.name, color },
        showCursorLabels: 'always',
      },
    }),
    [session, language, user.id, user.name, color, uploadFile],
  )
  useEffect(() => {
    // The write capability arrives before the first sync and can change after a reconnect.
    // Update presence without replacing the editor that is about to receive focus.
    provider.awareness.setLocalStateField('user', { id: user.id, name: user.name, color, canEdit })
  }, [provider, editor, user.id, user.name, color, canEdit])

  const createSubPage = useCreateSubPage(editor as unknown as PageEditor, pageId)
  usePastedBlockViews(editor as unknown as PageEditor, pageId, editable && canEdit)

  useEffect(() => {
    if (!onContentChange) return
    const report = () => onContentChange(hasPageContent(editor.document))
    const stop = editor.onChange(report, true)
    report()
    return stop
  }, [editor, onContentChange])

  // Connection, saving and presence, reported to the page around the editor.
  useEffect(() => {
    let stopped = false
    const sync = watchSync(
      provider,
      doc,
      onStatus,
      canEdit ? offlineUpdates?.current : undefined,
      canEdit
        ? () => {
            const page = queryClient.getQueryData<PageOut>(pageKeys.page(pageId))
            projectActivityEdited(page?.project_id)
          }
        : undefined,
    )
    const onAwareness = () => {
      // Recreating the editor can update awareness while React is rendering it.
      queueMicrotask(() => {
        if (stopped) return
        const people = new Map<string, PagePerson>()
        for (const [clientId, state] of provider.awareness.getStates()) {
          const other = (state as { user?: AwarenessUser }).user
          if (clientId === doc.clientID || !other?.id || !other.name || other.id === user.id)
            continue
          const known = people.get(other.id)
          people.set(other.id, {
            id: other.id,
            name: other.name,
            canEdit: Boolean(other.canEdit) || Boolean(known?.canEdit),
          })
        }
        onPeople([...people.values()].sort((a, b) => a.name.localeCompare(b.name)))
      })
    }

    const onAwarenessChange = ({
      added,
      updated,
      removed,
    }: {
      added: number[]
      updated: number[]
      removed: number[]
    }) => {
      // BlockNote publishes the local user when the editor is recreated during render.
      if ([...added, ...updated, ...removed].some((id) => id !== doc.clientID)) onAwareness()
    }
    provider.awareness.on('change', onAwarenessChange)
    onAwareness()

    controlsRef.current = { reconnect: sync.reconnect }

    return () => {
      stopped = true
      sync.stop()
      provider.awareness.off('change', onAwarenessChange)
      controlsRef.current = null
    }
  }, [
    session,
    doc,
    provider,
    editor,
    user.id,
    onStatus,
    onPeople,
    controlsRef,
    offlineUpdates,
    canEdit,
    queryClient,
    pageId,
  ])

  const connected = useCallback(() => provider.wsconnected && provider.synced, [provider])
  useKeptTyping(pageId, doc, canEdit ? offlineUpdates : undefined, connected)

  useEffect(() => {
    if (!ready || !onReady) return
    if (!editable || !canEdit) return onReady(null)
    return onReady((typed, focus) => {
      if (!session.writable() || !editor.isEditable) return
      const first = editor.document[0]
      if (first) editor.setTextCursorPosition(first, 'start')
      if (focus) editor.focus()
      if (typed) typeInto(editor.prosemirrorView, typed)
    })
  }, [ready, onReady, editable, canEdit, editor, session])

  const toolbars = (
    <>
      <CommentsInEditor />
      <SelectionToolbar />
      <EditorSlashMenu
        editor={editor}
        pageId={pageId}
        createSubPage={createSubPage}
        openTemplates={editable ? openTemplates : undefined}
      />
    </>
  )

  return (
    <>
      {!ready && fallback}
      <div hidden={!ready}>
        <EditorColorScheme>
          <BlockNoteView
            editor={editor}
            editable={editable && canEdit}
            theme={editorTheme}
            slashMenu={false}
            sideMenu={false}
            portalElements={FLOATING_ON_BODY}
            formattingToolbar={false}
            className="syna-editor"
          >
            <BlockSideMenu />
            <ColumnsInEditor />
            <PortalElementOverride target={document.body}>
              {writing ? (
                <WritingTools
                  {...writing}
                  editor={editor}
                  provider={provider}
                  pageId={pageId}
                  editable={editable}
                  language={language}
                >
                  {toolbars}
                </WritingTools>
              ) : (
                toolbars
              )}
              <ReferenceMenu />
              <LivingBlockHost />
              <EmbedHost />
              <SyncedBlockHost />
              <WhiteboardOverlay />
              {suggestionMenus.map((menu) => (
                <SuggestionMenuController
                  key={menu.triggerCharacter}
                  triggerCharacter={menu.triggerCharacter}
                  getItems={(query) => menu.getItems(editor, query)}
                />
              ))}
            </PortalElementOverride>
          </BlockNoteView>
        </EditorColorScheme>
      </div>
    </>
  )
}

function EditorSlashMenu({
  editor,
  pageId,
  createSubPage,
  openTemplates,
}: {
  editor: PageEditor
  pageId: string
  createSubPage: () => void
  openTemplates?: () => void
}) {
  const { t } = useTranslation('pages')
  const writing = useWritingControls()
  const synced = useSyncedBlocksEnabled()
  const findSnippets = useFindSnippets(editor)
  return (
    <SuggestionMenuController
      triggerCharacter="/"
      getItems={async (query) => {
        const items = slashMenuItems(editor, t, pageId, createSubPage, openTemplates)
        if (synced) items.push(...syncedBlockSlashItems(editor, pageId))
        items.push(...snippetSlashItems(editor, await findSnippets()))
        if (writing?.enabled && writing.editable) {
          items.push(
            {
              title: t('writing.title'),
              group: t('writing.title'),
              icon: <Sparkles aria-hidden />,
              onItemClick: () => requestAnimationFrame(() => writing.open()),
            },
            {
              title: t('writing.ask'),
              group: t('writing.title'),
              icon: <MessageCircle aria-hidden />,
              onItemClick: () => requestAnimationFrame(() => writing.open(true)),
            },
          )
        }
        return filterSuggestionItems(items, query)
      }}
      suggestionMenuComponent={SlashMenu}
    />
  )
}
