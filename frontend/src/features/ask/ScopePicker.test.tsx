import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { useState } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { useScopePlaces } from './scope'
import type { Scope } from './scope'
import { ScopePicker } from './ScopePicker'

const north = { id: 'w1', slug: 'north', name: 'North', kind: 'company', role: 'viewer' }
const south = { id: 'w2', slug: 'south', name: 'South', kind: 'company', role: 'editor' }
const guest = { id: 'w3', slug: 'guest', name: 'Visited', kind: 'company', role: 'guest' }
const project = (id: string, name: string, workspace: string, isDefault = false) =>
  ({ id, slug: id, name, workspace_id: workspace, is_default: isDefault }) as Project

function renderPicker(value: Scope | null) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.me, {
    user: { id: 'me', name: 'Ada' },
    workspaces: [north, south, guest],
  })
  client.setQueryData(queryKeys.projects('w1'), [project('p0', 'Only one', 'w1', true)])
  client.setQueryData(queryKeys.projects('w2'), [
    project('p1', 'General', 'w2', true),
    project('p2', 'Migration', 'w2'),
  ])
  client.setQueryData(queryKeys.projects('w3'), [project('p9', 'Hidden', 'w3')])
  const onChange = vi.fn()
  function Harness() {
    const [open, setOpen] = useState(true)
    const places = useScopePlaces()
    return (
      <ScopePicker
        value={value}
        places={places}
        onChange={onChange}
        open={open}
        onOpenChange={setOpen}
      >
        <button type="button">Scope</button>
      </ScopePicker>
    )
  }
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <Harness />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return {
    onChange,
    filter: screen.getByRole('combobox', { name: 'Filter workspaces and projects' }),
  }
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

it('lists every workspace the person reads and none they only visit as a guest', () => {
  renderPicker({ kind: 'all' })
  const list = screen.getByRole('listbox', { name: 'Where to search' })
  const options = within(list).getAllByRole('option')
  // The text of an option, without the badge that marks its workspace.
  const said = (option: HTMLElement) => {
    const copy = option.cloneNode(true) as HTMLElement
    copy.querySelectorAll('[aria-hidden]').forEach((node) => node.remove())
    return copy.textContent
  }
  expect(options.map(said)).toEqual(['All my workspaces', 'North', 'South'])
  // Each workspace wears its coloured letter badge, as everywhere else.
  expect(
    options.slice(1).map((option) => option.querySelector('[aria-hidden]')?.textContent),
  ).toEqual(['N', 'S'])
  expect(options[0]).toHaveAttribute('aria-selected', 'true')
  expect(screen.queryByText('Visited')).toBeNull()
})

it('opens a workspace onto its projects and chooses one from the keyboard', () => {
  const { onChange, filter } = renderPicker({ kind: 'all' })
  // A workspace with only one project still offers it: the workspace is wider.
  expect(screen.getByRole('button', { name: 'Show the projects of North' })).toBeInTheDocument()
  fireEvent.keyDown(filter, { key: 'ArrowDown' })
  fireEvent.keyDown(filter, { key: 'ArrowDown' })
  fireEvent.keyDown(filter, { key: 'ArrowRight' })
  expect(screen.getByRole('option', { name: 'Migration' })).toBeInTheDocument()
  fireEvent.keyDown(filter, { key: 'ArrowRight' })
  fireEvent.keyDown(filter, { key: 'ArrowDown' })
  fireEvent.keyDown(filter, { key: 'Enter' })
  expect(onChange).toHaveBeenCalledWith(
    expect.objectContaining({
      kind: 'project',
      workspace: expect.objectContaining({ id: 'w2' }),
      project: expect.objectContaining({ id: 'p2' }),
    }),
  )
})

it('filters workspaces and projects, naming the workspace of a project', () => {
  const { onChange, filter } = renderPicker(null)
  fireEvent.change(filter, { target: { value: 'nothing' } })
  expect(screen.getByRole('status')).toHaveTextContent('No workspace or project matches.')
  fireEvent.change(filter, { target: { value: 'only' } })
  expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
    'Only oneNorth',
  ])
  fireEvent.change(filter, { target: { value: 'migr' } })
  const options = screen.getAllByRole('option')
  expect(options.map((option) => option.textContent)).toEqual(['MigrationSouth'])
  fireEvent.keyDown(filter, { key: 'Enter' })
  expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ kind: 'project' }))
})

it('shows the chosen project inside its open workspace', () => {
  renderPicker({
    kind: 'project',
    workspace: south as Workspace,
    project: project('p2', 'Migration', 'w2'),
  })
  expect(screen.getByRole('option', { name: 'Migration' })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: 'Hide the projects of South' })).toHaveAttribute(
    'aria-expanded',
    'true',
  )
})
