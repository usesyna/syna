import { render, screen } from '@testing-library/react'
import { Tooltip as TooltipPrimitive } from 'radix-ui'
import { describe, expect, it } from 'vitest'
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

function show(type: Property['type'], value: unknown) {
  return render(
    <TooltipPrimitive.Provider>
      <CellDisplay prop={prop(type)} value={value} ctx={ctx} />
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
