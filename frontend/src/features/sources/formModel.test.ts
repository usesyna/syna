import { describe, expect, it } from 'vitest'
import { fieldsOf, getAt, initialValues, setAt, stableJson, toPayload, validate } from './formModel'

const schema = {
  $defs: {
    Mapping: {
      type: 'object',
      properties: {
        title: { type: 'string', default: 'title', minLength: 1, title: 'Title' },
      },
    },
  },
  properties: {
    repositories: {
      type: 'array',
      items: { type: 'string', pattern: '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$' },
      examples: [['octocat/hello-world']],
      title: 'Repositories',
    },
    start_date: { anyOf: [{ type: 'string', format: 'date' }, { type: 'null' }], default: null },
    issues: { type: 'boolean', default: true },
    auth: { type: 'string', enum: ['service_account', 'oauth'] },
    max_payload_bytes: { type: 'integer', default: 1048576, minimum: 1, maximum: 16777216 },
    api_url: { type: 'string', default: 'https://api.github.com' },
    mapping: { $ref: '#/$defs/Mapping', title: 'Field mapping' },
  },
  required: ['auth'],
  type: 'object',
}

describe('fieldsOf', () => {
  const fields = fieldsOf(schema)
  const byName = Object.fromEntries(fields.map((field) => [field.name, field]))

  it('reads the kind of every field', () => {
    expect(fields.map((field) => [field.name, field.kind])).toEqual([
      ['repositories', 'list'],
      ['start_date', 'date'],
      ['issues', 'boolean'],
      ['auth', 'enum'],
      ['max_payload_bytes', 'number'],
      ['api_url', 'text'],
      ['mapping', 'group'],
    ])
  })

  it('keeps what the form needs to say', () => {
    expect(byName.start_date?.nullable).toBe(true)
    expect(byName.auth?.required).toBe(true)
    expect(byName.auth?.options).toEqual(['service_account', 'oauth'])
    expect(byName.repositories?.example).toBe('octocat/hello-world')
    expect(byName.repositories?.pattern).toContain('/')
    expect(byName.start_date?.title).toBe('Start date')
    expect(byName.mapping?.fields[0]?.path).toBe('mapping.title')
  })
})

describe('values', () => {
  const fields = fieldsOf(schema)

  it('starts from the defaults, a required choice on its first option', () => {
    expect(initialValues(fields)).toEqual({
      repositories: [],
      start_date: '',
      issues: true,
      auth: 'service_account',
      max_payload_bytes: '1048576',
      api_url: 'https://api.github.com',
      mapping: { title: 'title' },
    })
  })

  it('starts from saved values when there are some', () => {
    const values = initialValues(fields, { repositories: ['a/b'], start_date: '2026-01-02' })
    expect(values.repositories).toEqual(['a/b'])
    expect(values.start_date).toBe('2026-01-02')
  })

  it('sends typed values and leaves empty optional text out', () => {
    const values = {
      ...initialValues(fields),
      repositories: ['acme/web', '', ' acme/api '],
      api_url: '',
    }
    expect(toPayload(fields, values)).toEqual({
      repositories: ['acme/web', 'acme/api'],
      start_date: null,
      issues: true,
      auth: 'service_account',
      max_payload_bytes: 1048576,
      mapping: { title: 'title' },
    })
  })

  it('sets and reads nested values without changing the original', () => {
    const values = { mapping: { title: 'a' } }
    const next = setAt(values, 'mapping.title', 'b')
    expect(getAt(next, 'mapping.title')).toBe('b')
    expect(values.mapping.title).toBe('a')
  })

  it('compares JSON whatever the order of keys', () => {
    expect(stableJson({ b: 1, a: { d: 2, c: 3 } })).toBe(stableJson({ a: { c: 3, d: 2 }, b: 1 }))
  })
})

describe('validate', () => {
  const fields = fieldsOf(schema)
  const valid = initialValues(fields)

  it('accepts the defaults', () => {
    expect(validate(fields, valid)).toEqual({})
  })

  it('names each problem by its path', () => {
    const errors = validate(fields, {
      ...valid,
      auth: '',
      repositories: ['not a repository'],
      max_payload_bytes: '0',
      mapping: { title: '' },
    })
    expect(errors).toEqual({
      auth: { key: 'required' },
      repositories: { key: 'pattern', params: { value: 'not a repository' } },
      max_payload_bytes: { key: 'min', params: { min: 1 } },
    })
  })

  it('says when a number is not one', () => {
    expect(validate(fields, { ...valid, max_payload_bytes: 'lots' })).toEqual({
      max_payload_bytes: { key: 'number' },
    })
  })
})
