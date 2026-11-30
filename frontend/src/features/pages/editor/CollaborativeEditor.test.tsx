import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { BlockNoteEditor } from '@blocknote/core'
import { act, render, renderHook, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useTitleFocus } from '../page/holdTyping'
import { expect, it, vi } from 'vitest'
import { WebsocketProvider } from 'y-websocket'
import { Doc } from 'yjs'
import CollaborativeEditor from './CollaborativeEditor'
import { getSession } from './realtimeSession'

vi.mock('./realtimeSession', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./realtimeSession')>()),
  getSession: vi.fn(),
  holdSession: () => () => undefined,
}))
vi.mock('./useCreateSubPage', () => ({ useCreateSubPage: () => () => undefined }))
vi.mock('@blocknote/mantine', () => ({
  BlockNoteView: ({ editor }: { editor: BlockNoteEditor }) => (
    <div>
      Editor body
      <div ref={(node) => (node ? editor.mount(node) : editor.unmount())} />
    </div>
  ),
}))

function session() {
  const doc = new Doc()
  const provider = new WebsocketProvider('ws://localhost', 'row', doc, {
    connect: false,
    disableBc: true,
  })
  vi.mocked(getSession).mockReturnValue({
    doc,
    provider,
    writable: () => true,
    subscribeWrite: () => () => undefined,
  })

  return { doc, provider }
}

function renderEditor(onReady?: ReturnType<typeof useTitleFocus>['onEditorReady']) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <CollaborativeEditor
        pageId="row"
        user={{ id: 'a', name: 'Ada' }}
        canEdit
        onReady={onReady}
        editable
        controlsRef={{ current: null }}
        fallback={<div>Loading editor</div>}
        onPeople={() => undefined}
        onStatus={() => undefined}
        onWriteCapability={() => undefined}
        uploadFile={async () => ''}
      />
    </QueryClientProvider>,
  )
}

it('shows the body when a reused session syncs before the editor subscribes', () => {
  const { doc, provider } = session()
  provider.synced = true
  // The render sees the busy socket. By the time effects can subscribe it has caught up.
  vi.spyOn(provider, 'synced', 'get').mockReturnValueOnce(false)
  const { unmount } = renderEditor()
  try {
    expect(screen.getByText('Editor body')).toBeVisible()
    expect(screen.queryByText('Loading editor')).toBeNull()
  } finally {
    unmount()
    provider.destroy()
    doc.destroy()
  }
})

it('replays typed and pasted paragraph breaks when the body syncs', async () => {
  const { doc, provider } = session()
  const { result } = renderHook(() => useTitleFocus())
  const { container, unmount } = renderEditor(result.current.onEditorReady)
  const title = document.createElement('textarea')
  container.prepend(title)
  const user = userEvent.setup()
  try {
    title.focus()
    result.current.requestFocus(title)
    await user.keyboard('first{Enter}second')
    await user.paste(' line\nthird')
    await act(() => {
      provider.synced = true
    })
    const paragraphs = container.querySelectorAll('[data-content-type="paragraph"]')
    expect(Array.from(paragraphs, (p) => p.textContent)).toEqual(['first', 'second line', 'third'])
  } finally {
    unmount()
    provider.destroy()
    doc.destroy()
  }
})
