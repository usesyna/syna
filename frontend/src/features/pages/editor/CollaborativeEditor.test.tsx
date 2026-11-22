import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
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
vi.mock('@blocknote/mantine', () => ({ BlockNoteView: () => <div>Editor body</div> }))

it('shows the body when a reused session syncs before the editor subscribes', () => {
  const doc = new Doc()
  const provider = new WebsocketProvider('ws://localhost', 'row', doc, {
    connect: false,
    disableBc: true,
  })
  provider.synced = true
  // The render sees the busy socket. By the time effects can subscribe it has caught up.
  vi.spyOn(provider, 'synced', 'get').mockReturnValueOnce(false)
  vi.mocked(getSession).mockReturnValue({
    doc,
    provider,
    writable: () => true,
    subscribeWrite: () => () => undefined,
  })

  const { unmount } = render(
    <QueryClientProvider client={new QueryClient()}>
      <CollaborativeEditor
        pageId="row"
        user={{ id: 'a', name: 'Ada' }}
        canEdit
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
  try {
    expect(screen.getByText('Editor body')).toBeVisible()
    expect(screen.queryByText('Loading editor')).toBeNull()
  } finally {
    unmount()
    provider.destroy()
    doc.destroy()
  }
})
