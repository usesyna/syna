import { describe, expect, it } from 'vitest'
import { suggestionPlace } from './api'

const item = { workspace_id: 'w1', workspace_name: 'Acme', project_name: 'Launch' }

describe('where a suggestion lives', () => {
  it('names the project inside the current workspace', () => {
    expect(suggestionPlace(item, 'w1')).toBe('Launch')
  })

  it('names the workspace too when the suggestion is from another', () => {
    expect(suggestionPlace(item, 'w2')).toBe('Acme / Launch')
  })

  it('names the project when no workspace is current', () => {
    expect(suggestionPlace(item)).toBe('Launch')
  })

  it('says nothing the server did not say', () => {
    expect(suggestionPlace({ ...item, project_name: '' }, 'w1')).toBe('')
  })
})
