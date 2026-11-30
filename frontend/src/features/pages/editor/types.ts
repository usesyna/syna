import type { RefObject } from 'react'
import type { SyncStatus } from '../page/syncStatus'

/** Someone else on the page right now, from the presence the editors share. */
export interface PagePerson {
  id: string
  name: string
  canEdit: boolean
}

/** What the page can ask of the editor once it has loaded. */
export interface EditorControls {
  /** Try the connection again, for example after signing in in another tab. */
  reconnect: () => void
}

export type EditorReady = (
  focusStart: ((typed: string, focus: boolean) => void) | null,
) => () => void

export interface CollaborativeEditorProps {
  /** Local edits kept by the page while the redacted snapshot replaces its editor. */
  offlineUpdates?: RefObject<Uint8Array[]>
  pageId: string
  openTemplates?: () => void
  writing?: { workspaceId: string; workspaceSlug: string; levelRank: number; active: boolean }
  user: { id: string; name: string }
  /** Whether this person may change the page at all (editors and above). */
  canEdit: boolean
  /** False while the connection cannot be trusted with changes. */
  editable: boolean
  onWriteCapability: (writable: boolean) => void
  onStatus: (status: SyncStatus) => void
  onPeople: (people: PagePerson[]) => void
  controlsRef: RefObject<EditorControls | null>
  /**
   * Registers the focus action once the body has synced: it writes `typed` at the start and,
   * with `focus`, puts the cursor there. A read-only body supplies null.
   */
  onReady?: EditorReady
  onContentChange?: (hasContent: boolean) => void
  /** Stores a pasted, dropped or chosen file and resolves to its URL. */
  uploadFile: (file: File) => Promise<string>
}
