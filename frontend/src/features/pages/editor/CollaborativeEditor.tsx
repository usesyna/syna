import { filterSuggestionItems } from '@blocknote/core'
import { en, it } from '@blocknote/core/locales'
import { withCollaboration } from '@blocknote/core/yjs'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/mantine/style.css'
import {
  PortalElementOverride,
  SuggestionMenuController,
  useCreateBlockNote,
} from '@blocknote/react'
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { identityFor } from '@/components/ui/Avatar'
import { initialSnapshot, SETTLE_MS, syncStatus } from '../page/syncStatus'
import type { SyncSnapshot } from '../page/syncStatus'
import './editor.css'
import { BlockSideMenu } from './BlockMenu'
import { getSession, holdSession } from './realtimeSession'
import type { RealtimeSession } from './realtimeSession'
import { pageSchema } from './schema'
import { slashMenuItems, suggestionMenus } from './suggestionMenus'
import { editorTheme } from './theme'
import type { CollaborativeEditorProps, PagePerson } from './types'

// The XML fragment of the Yjs document the server reads (backend pages/document.py).
const FRAGMENT = 'document-store'
const CLOSE_UNAUTHENTICATED = 4401
const CLOSE_FORBIDDEN = 4403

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

/** The page editor, bound to the shared document of the page through the realtime endpoint. */
export default function CollaborativeEditor(props: CollaborativeEditorProps) {
  const { pageId } = props
  const subscribe = useCallback(() => holdSession(pageId), [pageId])
  const session = useSyncExternalStore(subscribe, () => getSession(pageId))
  return <BoundEditor key={pageId} session={session} {...props} />
}

function BoundEditor({
  session,
  user,
  canEdit,
  editable,
  onStatus,
  onPeople,
  controlsRef,
  onReady,
  uploadFile,
}: CollaborativeEditorProps & { session: RealtimeSession }) {
  const { t, i18n } = useTranslation('pages')
  const language = i18n.resolvedLanguage === 'it' ? 'it' : 'en'
  const { doc, provider } = session

  const editor = useCreateBlockNote(
    withCollaboration({
      schema: pageSchema,
      dictionary: language === 'it' ? it : en,
      uploadFile,
      collaboration: {
        provider,
        fragment: doc.getXmlFragment(FRAGMENT),
        user: { id: user.id, name: user.name, color: cursorColor(user.name), canEdit },
        showCursorLabels: 'always',
      },
    }),
    [session, language, user.id, user.name, canEdit, uploadFile],
  )

  // Connection, saving and presence, reported to the page around the editor.
  useEffect(() => {
    const snapshot: SyncSnapshot = {
      ...initialSnapshot,
      connection: provider.wsconnected ? 'connected' : 'connecting',
      synced: provider.synced,
      everSynced: provider.synced,
    }
    let timer: ReturnType<typeof setTimeout> | null = null
    const report = () => {
      onStatus(syncStatus(snapshot, Date.now()))
      if (timer) clearTimeout(timer)
      // Report again once the latest change had time to be stored.
      if (snapshot.lastLocalChange !== null) {
        const left = snapshot.lastLocalChange + SETTLE_MS - Date.now()
        if (left > 0) timer = setTimeout(report, left + 50)
      }
    }
    const onConnection = ({ status }: { status: SyncSnapshot['connection'] }) => {
      snapshot.connection = status
      if (status !== 'connected') snapshot.synced = false
      report()
    }
    const onSync = (synced: boolean) => {
      snapshot.synced = synced
      if (synced) {
        snapshot.everSynced = true
        snapshot.closed = null
        if (snapshot.unsent) {
          // What was typed offline has just been sent: the server stores it shortly.
          snapshot.unsent = false
          snapshot.lastLocalChange = Date.now()
        }
      }
      report()
    }
    const onClosed = ({ code }: { code: number }) => {
      if (code === CLOSE_UNAUTHENTICATED) snapshot.closed = 'unauthenticated'
      else if (code === CLOSE_FORBIDDEN) snapshot.closed = 'forbidden'
      report()
    }
    const onUpdate = (_update: Uint8Array, origin: unknown) => {
      // Updates coming from the server are not this person's work.
      if (origin === provider) return
      snapshot.lastLocalChange = Date.now()
      if (snapshot.connection !== 'connected' || !snapshot.synced) snapshot.unsent = true
      report()
    }
    const onAwareness = () => {
      const people = new Map<string, PagePerson>()
      for (const [clientId, state] of provider.awareness.getStates()) {
        const other = (state as { user?: AwarenessUser }).user
        if (clientId === doc.clientID || !other?.id || !other.name || other.id === user.id) continue
        const known = people.get(other.id)
        people.set(other.id, {
          id: other.id,
          name: other.name,
          canEdit: Boolean(other.canEdit) || Boolean(known?.canEdit),
        })
      }
      onPeople([...people.values()].sort((a, b) => a.name.localeCompare(b.name)))
    }

    provider.on('status', onConnection)
    provider.on('sync', onSync)
    provider.on('closed', onClosed)
    doc.on('update', onUpdate)
    provider.awareness.on('change', onAwareness)
    report()
    onAwareness()

    controlsRef.current = {
      reconnect: () => {
        snapshot.closed = null
        report()
        provider.connect()
      },
      focusStart: () => {
        // Focus moved before the first sync is lost while the document loads.
        const focus = () =>
          requestAnimationFrame(() => {
            const first = editor.document[0]
            if (first) editor.setTextCursorPosition(first, 'start')
            editor.focus()
          })
        if (provider.synced) focus()
        else provider.once('sync', focus)
      },
    }
    onReady?.()

    return () => {
      if (timer) clearTimeout(timer)
      provider.off('status', onConnection)
      provider.off('sync', onSync)
      provider.off('closed', onClosed)
      doc.off('update', onUpdate)
      provider.awareness.off('change', onAwareness)
      controlsRef.current = null
    }
  }, [doc, provider, editor, user.id, onStatus, onPeople, controlsRef, onReady])

  return (
    <BlockNoteView
      editor={editor}
      editable={editable}
      theme={editorTheme}
      slashMenu={false}
      sideMenu={false}
      portalElements={FLOATING_ON_BODY}
      className="syna-editor"
    >
      <BlockSideMenu />
      <PortalElementOverride target={document.body}>
        <SuggestionMenuController
          triggerCharacter="/"
          getItems={async (query) => filterSuggestionItems(slashMenuItems(editor, t), query)}
        />
        {suggestionMenus.map((menu) => (
          <SuggestionMenuController
            key={menu.triggerCharacter}
            triggerCharacter={menu.triggerCharacter}
            getItems={(query) => menu.getItems(editor, query)}
          />
        ))}
      </PortalElementOverride>
    </BlockNoteView>
  )
}
