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
