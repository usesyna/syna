import type { RefObject } from 'react'
import type { SyncStatus } from '@/features/pages/page/syncStatus'
import type { CardTarget } from '../cards/links'
import type { BoardPerson } from './binding'

/** What the chrome around the canvas can ask of it once it has loaded. */
export interface BoardControls {
  /** Try the connection again, for example after signing in in another tab. */
  reconnect: () => void
  /** The board as an image file; null when there is nothing on it. */
  exportImage: (kind: 'png' | 'svg') => Promise<Blob | null>
}

export interface WhiteboardCanvasProps {
  whiteboardId: string
  /** Whether the board already has a stored preview when the editor opens it. */
  hasPreview: boolean
  user: { id: string; name: string }
  /** Whether this person may change the board at all (editors and above). */
  canEdit: boolean
  /** False while the connection cannot be trusted with changes, or in the trash. */
  editable: boolean
  /** Take the keyboard once loaded if the person has left focus at the opening position. */
  autoFocus: boolean
  /** The initial focus target when the board opens in a dialog. */
  focusFrom?: RefObject<HTMLElement | null>
  /** Show the stored scene without joining the session: the board is in the trash. */
  snapshot?: boolean
  onStatus: (status: SyncStatus) => void
  onPeople: (people: BoardPerson[]) => void
  /** From 0 to 1 while images upload, null otherwise. */
  onUploadProgress: (fraction: number | null) => void
  /** An image could not be uploaded. */
  onUploadFailed: () => void
  /** The stored scene is ready for a preview or the client just uploaded one. */
  onPreviewChanged: () => void
  /** Download the board as an image, from the canvas menu. */
  onDownload: (kind: 'png' | 'svg') => void
  controlsRef: RefObject<BoardControls | null>
  /** Opens the page or database of a card beside the board; without it, it opens as a page. */
  onOpenCard?: (target: CardTarget) => void
}
