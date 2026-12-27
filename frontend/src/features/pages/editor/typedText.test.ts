import { afterEach, expect, it } from 'vitest'
import * as Y from 'yjs'
import { typedText, watchTyping } from './typedText'
import type { Typed } from './typedText'

let stop = () => {}
afterEach(() => stop())

/** A page with paragraphs of others, and what is written in it from here on. */
function open(...paragraphs: string[]) {
  const others = new Y.Doc()
  const add = (doc: Y.Doc, text: string) => {
    const element = new Y.XmlElement('paragraph')
    const line = new Y.XmlText()
    doc.getXmlFragment('page').push([element])
    element.push([line])
    line.insert(0, text)
    return line
  }
  for (const text of paragraphs) add(others, text)
  const doc = new Y.Doc()
  Y.applyUpdate(doc, Y.encodeStateAsUpdate(others))
  const updates: Uint8Array[] = []
  doc.on('update', (update: Uint8Array) => updates.push(update))
  const typed: Typed = []
  stop = watchTyping(doc, typed)
  const page = doc.getXmlFragment('page')
  return {
    doc,
    page,
    line: (at: number) => (page.get(at) as Y.XmlElement).get(0) as Y.XmlText,
    add: (text: string) => add(doc, text),
    text: () => typedText(doc, updates, typed),
  }
}
const key = (data: string, inputType = 'insertText') =>
  window.dispatchEvent(new InputEvent('beforeinput', { data, inputType }))
function type(line: Y.XmlText, at: number, text: string) {
  for (const [index, letter] of [...text].entries()) {
    key(letter)
    line.insert(at + index, letter)
  }
}

it('tells what this person typed from the paragraph around it', () => {
  const { page, line, text } = open('Before and ', 'Untouched', 'Deleted')
  expect(text()).toEqual({ typed: '', whole: '' })
  type(line(0), 11, 'after')
  type(line(0), 7, 'still ')
  type(line(2), 0, 'x')
  page.delete(2, 1)
  expect(text()).toEqual({ typed: 'still  … after', whole: 'Before still and after' })
})

it('does not take for typed the words of others that the editor writes again', () => {
  const { doc, line, add, text } = open('Salary of Anna')
  type(line(0), 14, '!')
  // Enter in the middle: the second half is written again in a paragraph of its own.
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }))
  doc.transact(() => {
    line(0).delete(10, 5)
    add('Anna!')
  })
  // The same just after a letter, as when a paragraph becomes a list.
  key('Salary of ')
  doc.transact(() => {
    line(0).delete(0, 10)
    add('Salary of ')
  })
  const { typed, whole } = text()
  expect(typed).toBe('')
  expect(whole).toContain('Anna!')
})

it('does not take for typed what is pasted, nor what comes from elsewhere', () => {
  const { line, text } = open('Text ')
  key('Pasted', 'insertFromPaste')
  line(0).insert(5, 'Pasted')
  key('a')
  line(0).insert(0, 'Written by a tool')
  expect(text().typed).toBe('')
})

it('takes a word the keyboard gives whole, and one it corrects among those typed', () => {
  const { doc, line, text } = open('')
  key('teh', 'insertCompositionText')
  line(0).insert(0, 'teh')
  key('the', 'insertReplacementText')
  doc.transact(() => {
    line(0).delete(1, 2)
    line(0).insert(1, 'he')
  })
  expect(text().typed).toBe('the')
})
