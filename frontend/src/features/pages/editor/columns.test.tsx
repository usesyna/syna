import { BlockNoteEditor } from '@blocknote/core'
import { en } from '@blocknote/core/locales'
import { getDefaultReactSlashMenuItems } from '@blocknote/react'
import { beforeAll, describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { columnsDictionary, isEmptiedColumn, withColumnItems } from './columns'
import { pageExtensions, pageSchema } from './schema'
import type { PageEditor } from './schema'

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

function editorWithColumns(): PageEditor {
  const t = i18n.getFixedT('en', 'pages')
  return BlockNoteEditor.create({
    schema: pageSchema,
    extensions: pageExtensions,
    dictionary: { ...en, multi_column: columnsDictionary(t, en.slash_menu.paragraph.group) },
  }) as unknown as PageEditor
}

describe('withColumnItems', () => {
  it('puts the column items at the end of the basic blocks, in the strings of the app', () => {
    const editor = editorWithColumns()
    const items = withColumnItems(getDefaultReactSlashMenuItems(editor), editor)
    const titles = items.map((item) => item.title)
    const two = titles.indexOf('2 columns')
    expect(titles[two + 1]).toBe('3 columns')
    const basic = en.slash_menu.paragraph.group
    expect(items[two]!.group).toBe(basic)
    expect(items[two - 1]!.group).toBe(basic)
    expect(titles.slice(two + 2, two + 4)).toEqual(['4 columns', '5 columns'])
    expect(items[two + 4]!.group).not.toBe(basic)
    expect(items.filter((item) => item.group === basic).at(-1)!.title).toBe('5 columns')
  })
})

describe('isEmptiedColumn', () => {
  const paragraph = (content: unknown[] = []) => ({
    id: 'p',
    type: 'paragraph',
    content,
    children: [],
  })

  it('is a column holding nothing but one empty paragraph', () => {
    expect(isEmptiedColumn({ id: 'c', type: 'column', children: [paragraph()] })).toBe(true)
    expect(
      isEmptiedColumn({
        id: 'c',
        type: 'column',
        children: [paragraph([{ type: 'text', text: 'x' }])],
      }),
    ).toBe(false)
    expect(isEmptiedColumn({ id: 'c', type: 'column', children: [paragraph(), paragraph()] })).toBe(
      false,
    )
    expect(isEmptiedColumn({ id: 'c', type: 'columnList', children: [paragraph()] })).toBe(false)
    expect(isEmptiedColumn(undefined)).toBe(false)
  })
})
