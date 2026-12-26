import { describe, expect, it } from 'vitest'
import type { AskProposal } from './api'
import {
  changedRows,
  diffHunks,
  firstLines,
  lineDiff,
  proposedDiagram,
  proposedRows,
  resultLink,
  rowChanges,
  updatedMarkdown,
  valueText,
} from './proposals'

const applied = (tool: string, result: Record<string, unknown>) =>
  ({ tool, status: 'applied', result }) as unknown as AskProposal

describe('proposals', () => {
  it('folds long unchanged stretches of a diff', () => {
    const before = ['a', 'b', 'c', 'd', 'e', 'f', 'g'].join('\n')
    const after = ['a', 'b', 'c', 'd', 'e', 'f', 'G'].join('\n')
    expect(diffHunks(lineDiff(before, after))).toEqual([
      { kind: 'skipped', count: 4 },
      { kind: 'same', text: 'e' },
      { kind: 'same', text: 'f' },
      { kind: 'removed', text: 'g' },
      { kind: 'added', text: 'G' },
    ])
  })

  it('adds the text at the end of the page when it appends', () => {
    const proposal = {
      arguments: { markdown: 'New line', mode: 'append' },
      preview: { current_markdown: 'Old' },
    } as unknown as AskProposal
    expect(updatedMarkdown(proposal)).toBe('Old\n\nNew line')
  })

  it('says every kind of value a row takes', () => {
    expect(valueText('Done')).toBe('Done')
    expect(valueText(3.5)).toBe('3.5')
    expect(valueText(true)).toBe('true')
    expect(valueText(['a', 'b'])).toBe('a, b')
    expect(valueText({ start: '2026-01-01', end: '2026-01-05' })).toBe('2026-01-01 → 2026-01-05')
    expect(valueText({ start: '2026-01-01' })).toBe('2026-01-01')
    expect(valueText(null)).toBeNull()
    expect(valueText('  ')).toBeNull()
    expect(valueText([])).toBeNull()
  })

  it('keeps every row a proposal adds, not only the first', () => {
    const proposal = {
      arguments: {
        rows: [
          { title: 'One', body: 'First' },
          { title: 'Two', values: { Status: 'Done' } },
        ],
      },
    } as unknown as AskProposal
    expect(proposedRows(proposal)).toEqual([
      { title: 'One', values: [], body: 'First' },
      { title: 'Two', values: [['Status', 'Done']], body: null },
    ])
  })

  it('names a value only in the property it was given to', () => {
    const id = '0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11'
    const proposal = {
      arguments: { rows: [{ values: { p1: [id], p2: id, p3: 'o1', p4: 'o1' } }] },
      preview: {
        names: { p1: 'Client', p2: 'Note', p3: 'State', 'p3:o1': 'Done' },
        linked: [{ id, name: 'Rossi', value: `p1:${id}` }],
      },
    } as unknown as AskProposal
    expect(proposedRows(proposal)[0]?.values).toEqual([
      ['Client', 'Rossi'],
      ['Note', id],
      ['State', 'Done'],
      ['p4', 'o1'],
    ])
  })

  it('tells the title a row had apart from the values it sets', () => {
    const proposal = {
      arguments: { title: 'New', values: { Owner: null } },
      preview: { target: { title: 'Old' } },
    } as unknown as AskProposal
    expect(rowChanges(proposal)).toEqual([
      { kind: 'title', before: 'Old', after: 'New' },
      { kind: 'value', key: 'Owner', after: null },
    ])
  })

  it('tells a title cleared from one left as it is', () => {
    const cleared = {
      arguments: { title: '' },
      preview: { target: { title: 'Old' } },
    } as unknown as AskProposal
    const left = { arguments: { values: { Done: true } } } as unknown as AskProposal
    expect(rowChanges(cleared)).toEqual([{ kind: 'title', before: 'Old', after: '' }])
    expect(rowChanges(left)).toEqual([{ kind: 'value', key: 'Done', after: 'true' }])
  })

  it('names the connections of a diagram by the labels of their nodes', () => {
    const proposal = {
      arguments: {
        nodes: [
          { id: 'a', label: 'Start' },
          { id: 'b', label: 'End' },
        ],
        edges: [{ from: 'a', to: 'b' }],
        next_to: 'shape-1',
      },
    } as unknown as AskProposal
    expect(proposedDiagram(proposal)).toEqual({
      nodes: [
        { id: 'a', label: 'Start', kind: 'rectangle', color: null },
        { id: 'b', label: 'End', kind: 'rectangle', color: null },
      ],
      edges: [{ from: 'Start', to: 'End', label: null }],
      direction: 'down',
      at: null,
      nextTo: 'shape-1',
    })
  })

  it('counts every line of a text it opens short', () => {
    expect(firstLines('\n\na\nb\nc', 2)).toEqual({ lines: ['a', 'b'], more: true, total: 3 })
  })

  it('links to what an applied proposal wrote', () => {
    expect(
      resultLink(
        applied('create_rows', {
          rows: [{ id: 'r1', uri: 'syna://page/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11' }],
        }),
      ),
    ).toEqual({ kind: 'item', href: '/pages/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11' })
    expect(
      resultLink(
        applied('create_whiteboard', {
          uri: 'syna://whiteboard/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11',
        }),
      ),
    ).toEqual({ kind: 'item', href: '/whiteboards/0d0d1c4e-6a52-4c8e-9f8b-0b8c3b5b8a11' })
    expect(
      resultLink(applied('post_message', { message: { id: 'm1', conversation_id: 'c9' } })),
    ).toEqual({ kind: 'conversation', conversationId: 'c9', messageId: 'm1' })
    expect(resultLink(applied('trash_page', { in_trash: true }))).toBeNull()
  })
})

it('changed rows show the names of what is given by id', () => {
  const rows = changedRows({
    tool: 'update_rows',
    arguments: { rows: [{ row_id: 'r1', values: { p1: ['o1', 'x1'], Notes: 'As said' } }] },
    preview: {
      rows: [{ id: 'r1', name: 'Rossi' }],
      names: { p1: 'State', 'p1:o1': 'Late' },
      linked: [{ id: 'x1', name: 'Order 7', value: 'p1:x1' }],
    },
  } as unknown as AskProposal)
  expect(rows).toEqual([
    {
      title: 'Rossi',
      values: [
        ['State', 'Late, Order 7'],
        ['Notes', 'As said'],
      ],
      body: null,
    },
  ])
})
