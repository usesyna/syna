import { expect, it } from 'vitest'
import * as Y from 'yjs'
import { typedText } from './typedText'

it('gives the paragraphs that were written in, whole, and no other', () => {
  const doc = new Y.Doc()
  const page = doc.getXmlFragment('page')
  const paragraph = (text: string) => {
    const element = new Y.XmlElement('paragraph')
    const line = new Y.XmlText()
    page.push([element])
    element.push([line])
    line.insert(0, text)
    return line
  }
  const first = paragraph('Before and ')
  paragraph('Untouched')
  const gone = paragraph('Deleted')
  const updates: Uint8Array[] = []
  doc.on('update', (update: Uint8Array) => updates.push(update))
  first.insert(first.length, 'after')
  first.insert(7, 'still ')
  gone.insert(0, 'x')
  page.delete(2, 1)
  paragraph('New')
  expect(typedText(doc, updates)).toBe('Before still and after\nNew')
  expect(typedText(doc, [])).toBe('')
})
