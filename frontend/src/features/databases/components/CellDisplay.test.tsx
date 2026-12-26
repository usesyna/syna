import { fireEvent, render, screen } from '@testing-library/react'
import { Tooltip as TooltipPrimitive } from 'radix-ui'
import { describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { Property } from '../model/types'
import { CellDisplay } from './CellDisplay'

const ctx = { locale: 'en-US', userName: () => undefined }
const prop = (type: Property['type']): Property => ({
  id: 'p',
  name: 'P',
  type,
  config: {},
  deleted_at: null,
})

function show(type: Property['type'], value: unknown, lineLimit?: 1 | 2 | 3 | 'all') {
  return render(
    <TooltipPrimitive.Provider>
      <CellDisplay prop={prop(type)} value={value} ctx={ctx} lineLimit={lineLimit} />
    </TooltipPrimitive.Provider>,
  )
}

describe('computed cells', () => {
  it('read a cell too large to compute quietly, not as an error', async () => {
    await i18n.changeLanguage('en')
    show('rollup', { error: 'Too large to compute', code: 'too_large' })
    expect(screen.getByText('Too large to compute')).toBeInTheDocument()
    expect(screen.queryByText("Can't compute")).not.toBeInTheDocument()
  })

  it('say so in Italian too', async () => {
    await i18n.changeLanguage('it')
    show('formula', { error: 'Too large to compute', code: 'too_large' })
    expect(screen.getByText('Troppo grande da calcolare')).toBeInTheDocument()
    await i18n.changeLanguage('en')
  })

  it('keep other errors as errors', () => {
    show('formula', { error: 'Division by zero' })
    expect(screen.getByText("Can't compute")).toBeInTheDocument()
  })

  it('show values without any hint of hidden related rows', () => {
    show('rollup', { type: 'number', value: 3 })
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
  })

  it('mark a rollup that left out values of the wrong type', async () => {
    await i18n.changeLanguage('en')
    show('rollup', { type: 'number', value: 3, ignored: 2 })
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: /2 related values were ignored/ })).toBeInTheDocument()
    expect(screen.queryByText("Can't compute")).not.toBeInTheDocument()
  })

  it('mark an empty rollup that ignored its only value, in Italian too', async () => {
    await i18n.changeLanguage('it')
    show('rollup', { type: 'number', value: null, ignored: 1 })
    expect(
      screen.getByRole('img', { name: /1 valore collegato è stato ignorato/ }),
    ).toBeInTheDocument()
    await i18n.changeLanguage('en')
  })
})

describe('table wrap limits', () => {
  it.each([
    ['title', 'The full title', 1, 'truncate'],
    ['text', 'The full text', 2, 'line-clamp-2'],
    ['url', 'https://example.com/long/path', 3, 'line-clamp-3'],
    ['text', 'All of this text', 'all', 'whitespace-pre-wrap'],
  ] as const)(
    'uses the requested limit for %s and keeps its full value',
    (type, value, limit, css) => {
      show(type, value, limit)
      expect(screen.getByTitle(value)).toHaveClass(css)
    },
  )

  it('wraps option labels and chip lists with the full readable names in their tooltips', () => {
    const options = [
      { id: 'a', name: 'One long option', color: 'default' },
      { id: 'b', name: 'Another option', color: 'default' },
    ]
    const people = { ...ctx, userName: (id: string) => (id === 'p1' ? 'Ada' : 'Alan') }
    render(
      <>
        <CellDisplay
          prop={{ ...prop('select'), config: { options } }}
          value="a"
          ctx={ctx}
          lineLimit={2}
        />
        <CellDisplay
          prop={{ ...prop('multi_select'), config: { options } }}
          value={['a', 'b']}
          ctx={ctx}
          lineLimit={3}
        />
        <CellDisplay prop={prop('person')} value={['p1', 'p2']} ctx={people} lineLimit="all" />
        <CellDisplay
          prop={prop('relation')}
          value={[{ id: 'r', title: 'Visible row', icon: null }]}
          ctx={ctx}
          lineLimit={2}
        />
      </>,
    )
    expect(screen.getByTitle('One long option').firstElementChild).toHaveClass('line-clamp-2')
    expect(screen.getByTitle('One long option, Another option')).toHaveClass('line-clamp-3')
    expect(screen.getByTitle('Ada, Alan')).not.toHaveClass('truncate')
    expect(screen.getByTitle('Visible row')).toHaveClass('line-clamp-2')
  })
})

describe('values that do not fit their type', () => {
  it('read as empty', () => {
    const { container } = render(
      <>
        <CellDisplay prop={prop('date')} value={null} ctx={ctx} />
        <CellDisplay prop={prop('date')} value={{ end: null }} ctx={ctx} />
        <CellDisplay prop={prop('multi_select')} value={[]} ctx={ctx} />
        <CellDisplay prop={prop('number')} value={null} ctx={ctx} />
        <CellDisplay prop={prop('relation')} value={[]} ctx={ctx} />
        <CellDisplay prop={prop('select')} value="gone" ctx={ctx} />
      </>,
    )
    expect(container.textContent).toBe('')
  })
})

describe('page cells', () => {
  it('show the readable pages as links that open them', async () => {
    await i18n.changeLanguage('en')
    const open = vi.fn()
    render(
      <CellDisplay
        prop={prop('page')}
        value={[
          { id: 'a', title: 'Handbook', icon: '📘' },
          { id: 'b', title: '', icon: null },
        ]}
        ctx={ctx}
        onOpenRelation={open}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /Handbook/ }))
    expect(open).toHaveBeenCalledWith({ id: 'a', title: 'Handbook', icon: '📘' })
    expect(screen.getByRole('button', { name: 'Untitled' })).toBeInTheDocument()
  })
})

describe('author cells', () => {
  const people = { locale: 'en-US', userName: () => 'Maya Rossi' }

  it('name the agent a person wrote through, after their name', async () => {
    await i18n.changeLanguage('en')
    const agent = { agent: 'mcp', client_name: 'Claude Code' } as const
    render(<CellDisplay prop={prop('created_by')} value="u1" ctx={people} agent={agent} />)
    expect(screen.getByText('Maya Rossi')).toBeInTheDocument()
    expect(screen.getByText('via Claude Code')).toBeInTheDocument()
  })

  it('say an agent did it when its client gave no name, and say it in Italian', async () => {
    const agent = { agent: 'mcp', client_name: null } as const
    const { unmount } = render(
      <CellDisplay prop={prop('last_edited_by')} value="u1" ctx={people} agent={agent} />,
    )
    expect(screen.getByText('via an agent')).toBeInTheDocument()
    unmount()
    await i18n.changeLanguage('it')
    render(<CellDisplay prop={prop('last_edited_by')} value="u1" ctx={people} agent={agent} />)
    expect(screen.getByText('tramite un agente')).toBeInTheDocument()
    await i18n.changeLanguage('en')
  })

  it('say the person did it from another server they linked', async () => {
    await i18n.changeLanguage('en')
    const agent = { agent: 'link', client_name: null } as const
    const { rerender } = render(
      <CellDisplay prop={prop('last_edited_by')} value="u1" ctx={people} agent={agent} />,
    )
    expect(screen.getByText('via another server')).toBeInTheDocument()
    const named = { ...agent, client_name: 'Syna at home.example' }
    rerender(<CellDisplay prop={prop('last_edited_by')} value="u1" ctx={people} agent={named} />)
    expect(screen.getByText('via Syna at home.example')).toBeInTheDocument()
  })

  it('say the assistant did it', async () => {
    await i18n.changeLanguage('en')
    render(
      <CellDisplay
        prop={prop('created_by')}
        value="u1"
        ctx={people}
        agent={{ agent: 'assistant', client_name: null }}
      />,
    )
    expect(screen.getByText('via the assistant')).toBeInTheDocument()
  })

  it('show only the person for a hand-made row, and ignore the agent on a person property', async () => {
    await i18n.changeLanguage('en')
    const { container } = render(
      <>
        <CellDisplay prop={prop('created_by')} value="u1" ctx={people} agent={null} />
        <CellDisplay
          prop={prop('person')}
          value={['u1']}
          ctx={people}
          agent={{ agent: 'mcp', client_name: 'Claude Code' }}
        />
      </>,
    )
    expect(container.textContent).not.toContain('via')
  })
})

it('shows who has not joined yet in grey, with what is known of them', async () => {
  await i18n.changeLanguage('it')
  const invited = {
    a: { id: 'a', state: 'pending', email: 'luca@partner.example', user_id: null },
    b: { id: 'b', state: 'expired', email: 'anna@partner.example', user_id: null },
    c: { id: 'c', state: 'invited', email: null, user_id: null },
  } as const
  const who = (id: string) => invited[id as 'a' | 'b' | 'c']
  const people = {
    locale: 'it',
    userName: (id: string) => who(id).email ?? 'Persona invitata',
    invited: who,
  }
  const { container } = render(
    <CellDisplay prop={prop('person')} value={['a', 'b', 'c']} ctx={people} />,
  )
  expect(container).toHaveTextContent('luca@partner.exampleIn attesa')
  expect(container).toHaveTextContent('anna@partner.exampleInvito scaduto')
  expect(screen.getByText('Persona invitata').parentElement).toHaveTextContent(/^Persona invitata$/)
})
