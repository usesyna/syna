import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { expect, it, vi } from 'vitest'
import type { Schemas } from '@/api/client'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import type { Property } from '../model/types'
import { FormBuilder } from './FormBuilder'

type Settings = Schemas['FormSettings']
type State = Schemas['FormEditorState']

const settings: Settings = {
  enabled: true,
  allow_internal: false,
  description: '',
  fields: [],
  confirmation: '',
  redirect_url: null,
  notify_user_ids: [],
}

const properties: Property[] = [
  { id: 'title', type: 'title', name: 'Name', config: {}, deleted_at: null },
  {
    id: 'status',
    type: 'status',
    name: 'Status',
    config: { options: [{ id: 'waiting', name: 'Waiting', color: 'default', group: 'to_do' }] },
    deleted_at: null,
  },
  { id: 'files', type: 'files', name: 'Files', config: {}, deleted_at: null },
]

function setup() {
  const save = vi.fn()
  const revoke = vi.fn()
  const setAccepting = vi.fn()
  const preview = vi.fn(async () => ({
    form: {
      title: 'Intake',
      description: '',
      fields: [
        {
          id: 'title',
          type: 'title' as const,
          label: 'Subject',
          help_text: '',
          required: true,
          default: null,
          choices: [],
          show_when: null,
        },
      ],
    },
    level_rank: 10,
    digest: 'current-preview',
  }))
  const publish = vi.fn()
  function Editor() {
    const [state, setState] = useState<State>({
      settings,
      public_url: null,
      public_active: false,
      needs_attention: false,
    })
    return (
      <FormBuilder
        state={state}
        properties={properties}
        people={[]}
        internalUrl="http://localhost/forms/view"
        save={async (updated) => {
          save(updated)
          const next = { ...state, settings: updated }
          setState(next)
          return next
        }}
        setAccepting={async (enabled) => {
          setAccepting(enabled)
          const next = { ...state, settings: { ...state.settings, enabled } }
          setState(next)
          return next
        }}
        preview={preview}
        publish={async (digest) => {
          publish(digest)
          const next = {
            ...state,
            public_url: 'http://localhost/share/form/token',
            public_active: true,
          }
          setState(next)
          return next
        }}
        revoke={async () => {
          revoke()
        }}
      />
    )
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <Editor />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { user: userEvent.setup(), save, setAccepting, preview, publish }
}

it('builds an ordered form with a required label and a hidden fixed value', async () => {
  await i18n.changeLanguage('en')
  const { user, save } = setup()
  const add = screen.getByRole('combobox', { name: 'Add field' })
  expect(within(add).queryByRole('option', { name: 'Files' })).toBeNull()
  await user.selectOptions(add, 'title')
  await user.selectOptions(add, 'status')
  await user.click(screen.getByText('Name', { selector: 'summary span' }))
  const titleField = screen.getByRole('button', { name: 'Move Name up' }).closest('li')!
  await user.type(within(titleField).getByRole('textbox', { name: 'Field label' }), 'Subject')
  await user.click(screen.getByText('Status', { selector: 'summary span' }))
  const statusField = screen.getByRole('button', { name: 'Move Status up' }).closest('li')!
  await user.click(within(statusField).getByRole('checkbox', { name: 'Hide this field' }))
  await user.selectOptions(screen.getByRole('combobox', { name: 'Fixed value' }), 'waiting')
  await user.click(screen.getByRole('button', { name: 'Move Status up' }))
  await user.click(screen.getByRole('button', { name: 'Save form' }))
  expect(save).toHaveBeenCalledWith(
    expect.objectContaining({
      fields: [
        expect.objectContaining({ property_id: 'status', hidden: true, default: 'waiting' }),
        expect.objectContaining({ property_id: 'title', label: 'Subject', required: true }),
      ],
    }),
  )
})

it('publishes only after a person confirms the preview and closes through the switch', async () => {
  await i18n.changeLanguage('en')
  const { user, preview, publish, save, setAccepting } = setup()
  await user.click(screen.getByRole('button', { name: 'Preview public form' }))
  const dialog = await screen.findByRole('dialog')
  expect(preview).toHaveBeenCalledOnce()
  expect(publish).not.toHaveBeenCalled()
  await user.type(within(dialog).getByRole('textbox', { name: 'Subject' }), 'Try a response')
  expect(save).not.toHaveBeenCalled()
  await user.click(within(dialog).getByRole('button', { name: 'Confirm and publish' }))
  expect(publish).toHaveBeenCalledWith('current-preview')
  expect(await screen.findByRole('textbox', { name: 'Public form link' })).toHaveValue(
    'http://localhost/share/form/token',
  )
  await user.click(screen.getByRole('switch', { name: 'Accept responses' }))
  expect(setAccepting).toHaveBeenCalledWith(false)
})
