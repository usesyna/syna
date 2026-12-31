import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import i18n from '@/i18n'
import type { FileUploader } from './api'
import { UploaderMark, useUploaderName } from './marks'

const person: FileUploader = {
  key: null,
  kind: 'person',
  user_id: null,
  name: null,
  client_name: null,
  owner_name: null,
}

function Who({ uploader }: { uploader: FileUploader }) {
  const name = useUploaderName()
  return (
    <p>
      <UploaderMark uploader={uploader} />
      {name(uploader)}
    </p>
  )
}

const show = (uploader: Partial<FileUploader>) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { enabled: false } } })}
    >
      <Who uploader={{ ...person, ...uploader }} />
    </QueryClientProvider>,
  )

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

it('names who added a file where it was brought in from, without the initials of a member', () => {
  const { container } = show({ name: 'Charles B' })
  expect(container.textContent).toBe('Charles B, from the import')
})

it('keeps the initials of a member, and does not name who is gone', () => {
  const member = show({ name: 'Sara Bianchi', user_id: 'sara', key: 'u:sara' })
  expect(member.container.textContent).toContain('SB')
  expect(member.container.textContent).not.toContain('from the import')
  member.unmount()
  show({})
  expect(screen.queryByText(/from the import/)).toBeNull()
})
