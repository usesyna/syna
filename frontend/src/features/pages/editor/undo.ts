import { createExtension } from '@blocknote/core'
import { yUndoPluginKey } from 'y-prosemirror'
import type { UndoManager } from 'yjs'
import type { PageEditor } from './schema'

export function isolateUndo(editor: PageEditor, edit: () => void, origin?: object) {
  const state = yUndoPluginKey.getState(editor.prosemirrorState) as
    { undoManager?: UndoManager } | undefined
  const manager = state?.undoManager
  const track = origin && manager && !manager.trackedOrigins.has(origin)
  if (track) manager.addTrackedOrigin(origin)
  manager?.stopCapturing()
  try {
    edit()
  } finally {
    manager?.stopCapturing()
    if (track) manager.removeTrackedOrigin(origin)
  }
}

/**
 * Makes an undo manager listen to its document again after a view let it go.
 *
 * The manager lives in the editor's state, but y-prosemirror destroys it
 * whenever a view of that state goes away (`yUndoPlugin`, its view's
 * `destroy`). The editor keeps its state and makes a new view each time it is
 * mounted again: React's strict mode mounts it twice in development, and a
 * page turning read-only and back remounts it anywhere. From then on the manager no
 * longer hears the document: it records nothing and undoes nothing. Destroying
 * keeps both stacks, so listening again is all it needs. Repeating it is
 * harmless: a document keeps one copy of each listener.
 */
function rearm(manager: UndoManager): void {
  manager.trackedOrigins.add(manager)
  manager.doc.on('afterTransaction', manager.afterTransactionHandler)
  manager.doc.on('destroy', manager.destroy)
}

const onMac =
  typeof navigator !== 'undefined' && /Mac|iP(hone|[oa]d)/.test(navigator.platform ?? '')

/**
 * Undo and redo in an editor bound to a shared document: what this person did,
 * never what others or the server wrote. Keeps the undo manager armed for as
 * long as the editor is mounted, and on a Mac lets Control+Z and
 * Shift+Control+Z do what Command+Z and Shift+Command+Z do (elsewhere Control
 * is the key already).
 */
export const collaborativeUndo = createExtension(({ editor }) => ({
  key: 'collaborativeUndo',
  mount: () => {
    const state = yUndoPluginKey.getState(editor.prosemirrorState) as
      { undoManager?: UndoManager } | undefined
    if (state?.undoManager) rearm(state.undoManager)
  },
  keyboardShortcuts: {
    'Ctrl-z': () => onMac && editor.undo(),
    'Shift-Ctrl-z': () => onMac && editor.redo(),
  },
}))
