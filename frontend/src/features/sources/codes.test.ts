import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { CONNECTION_CODES, FROM_CONNECTOR, makeSay } from './codes'
import en from './locales/en.json'
import it_ from './locales/it.json'

const say = (lng: 'en' | 'it') =>
  makeSay(i18n.getFixedT(lng, 'sources') as never, lng === 'en' ? 'en-US' : 'it-IT')

/** A translated sentence under `codes`, plural forms included. */
function translated(tree: unknown, code: string): boolean {
  let node = (tree as { codes: Record<string, unknown> }).codes
  const path = code.split('.')
  for (const part of path.slice(0, -1)) {
    node = node?.[part] as Record<string, unknown>
    if (!node || typeof node !== 'object') return false
  }
  const leaf = path.at(-1)!
  return (
    typeof node[leaf] === 'string' ||
    typeof node[`${leaf}_other`] === 'string' ||
    (typeof node[leaf] === 'object' && node[leaf] !== null)
  )
}

describe('the codes of the engine of connections', () => {
  it('each have a sentence in English and in Italian', () => {
    const missing = CONNECTION_CODES.filter(
      (code) => !translated(en, code) || !translated(it_, code),
    )
    expect(missing).toEqual([])
  })

  it('cover every problem code of the generated client', () => {
    const schema = readFileSync(resolve(process.cwd(), 'src/api/schema.d.ts'), 'utf8')
    const block = /ProblemCode:((?:\s*\|\s*'[a-z_]+')+)/.exec(schema)?.[1] ?? ''
    const codes = [...block.matchAll(/'([a-z_]+)'/g)].map((match) => match[1]!)
    expect(codes.length).toBeGreaterThan(5)
    const problems = (tree: { problems: Record<string, string> }) => tree.problems
    for (const code of codes) {
      expect(problems(en)[code], `en problems.${code}`).toBeTruthy()
      expect(problems(it_)[code], `it problems.${code}`).toBeTruthy()
    }
  })
})

describe('saying a coded sentence', () => {
  it('translates it with the values it states', () => {
    expect(say('en')('connection.connector_missing', { connector: 'jira' }, 'x')).toBe(
      'The “jira” connector is not installed on this instance.',
    )
    expect(say('it')('connection.destination_blocked', { host: 'a.example' }, 'x')).toContain(
      'a.example',
    )
    expect(say('it')('connection.check.discovered', { count: 3 }, 'x')).toBe(
      'Trovati 3 elementi che questa connessione può importare.',
    )
    expect(say('en')('connection.check.estimate', { items: 1, minutes: 2, note: null }, 'x')).toBe(
      'About 1 item; the first import should take about 2 min.',
    )
  })

  it('builds the summary of a run from its totals', () => {
    const totals = { created: 3, updated: 2, deleted: 0, failed: 1 }
    expect(say('en')('connection.run.summary', totals, 'x')).toBe(
      'Items: 3 new and 2 updated. 1 could not be stored.',
    )
    expect(say('it')('connection.run.summary', totals, 'x')).toBe(
      'Elementi: 3 nuovi e 2 aggiornati. 1 non ha potuto essere salvato.',
    )
    expect(
      say('en')('connection.run.summary', { created: 0, updated: 0, deleted: 0, failed: 0 }, 'x'),
    ).toBe('No changes.')
  })

  it('says the sentence inside another in the same language', () => {
    const params = {
      count: 5,
      last_message: 'The source did not answer in time.',
      last_message_code: 'connection.source_timeout',
      last_params: {},
    }
    expect(say('it')('connection.repeated_failures', params, 'x')).toBe(
      "Le ultime 5 importazioni sono fallite. L'ultima ha detto: La fonte non ha risposto in tempo.",
    )
    const stopped = {
      message: 'It stopped.',
      message_code: 'connection.internal_error',
      fix: 'Retry later.',
      fix_code: 'connection.fix.retry_later_see_log',
      problem_params: {},
    }
    expect(say('en')('connection.health.stopped', stopped, 'x')).toBe(
      'Stopped: The connector failed unexpectedly. Retry later. If it keeps failing, an operator finds the details in the server log.',
    )
  })

  it('lists the invalid fields without their values', () => {
    expect(
      say('en')(
        'connection.invalid_input',
        {
          fields: [
            { field: 'token', message: 'Field required' },
            { field: 'url', message: 'x' },
          ],
        },
        'x',
      ),
    ).toBe('The settings are not valid: token, url.')
  })

  it('keeps the server sentence for a connector, no code, or a code it does not know', () => {
    expect(say('it')(FROM_CONNECTOR, {}, 'Wrong token')).toBe('Wrong token')
    expect(say('it')(null, {}, 'Old row')).toBe('Old row')
    expect(say('it')(undefined, undefined, 'Old row')).toBe('Old row')
    expect(say('it')('connection.future.thing', { n: 1 }, 'Server words')).toBe('Server words')
    expect(say('it')('connection.future.thing', null)).toBe('')
  })
})
