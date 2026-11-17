import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { pendingSentence } from './ShareControl'

describe('pendingSentence', () => {
  const t = i18n.getFixedT('en', 'sharing')

  it('names new sub-pages and new files together', () => {
    expect(pendingSentence(t, 3, 2)).toBe('3 new sub-pages and 2 new files are not public yet.')
  })

  it('names one kind alone, in the singular when there is one', () => {
    expect(pendingSentence(t, 1, 0)).toBe('1 new sub-page is not public yet.')
    expect(pendingSentence(t, 0, 4)).toBe('4 new files are not public yet.')
  })

  it('reads naturally in Italian', () => {
    const it_ = i18n.getFixedT('it', 'sharing')
    expect(pendingSentence(it_, 2, 1)).toBe(
      '2 nuove sottopagine e 1 nuovo file non sono ancora pubblici.',
    )
  })
})
