import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import type { Level, Project } from '@/api/hooks'
import type { Conversation } from './api'
import { audienceSentence } from './audience'

const channel = { kind: 'channel', is_private: false } as Conversation
const project = { name: 'Engineering', visibility: 'workspace' } as Project
const level = { rank: 10, name: 'Internal' } as Level
const people = { me: 'ada', name: () => undefined }

function sentence(context: { project?: Project; level?: Level }, language = 'en'): string {
  return audienceSentence(
    channel,
    { project: context.project, level: context.level, memberCount: undefined, people },
    i18n.getFixedT(language, 'conversations'),
    i18n.getFixedT(language),
  )
}

describe('audienceSentence', () => {
  it('names the project and the level of a channel', () => {
    expect(sentence({ project, level })).toMatch(/^Everyone in Engineering up to /)
  })

  it('stays a true sentence for a guest, who is told neither', () => {
    expect(sentence({})).toBe('Everyone in the workspace who can open this channel')
    expect(sentence({}, 'it')).toBe('Chiunque nello spazio di lavoro possa aprire questo canale')
    expect(sentence({ project })).toBe('Everyone in the workspace who can open this channel')
  })
})
