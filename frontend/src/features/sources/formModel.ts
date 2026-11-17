/*
 * Forms generated from the JSON Schema a connector publishes for its settings
 * and for the input of its actions. Only what connectors use is understood:
 * strings (with formats and patterns), integers and numbers, booleans, enums,
 * lists of strings, nullable values (`anyOf` with null) and nested objects
 * through `$ref`. Anything else is shown as text.
 */

type Json = Record<string, unknown>

export type FieldKind =
  'text' | 'textarea' | 'number' | 'boolean' | 'enum' | 'list' | 'date' | 'group'

export interface FieldSpec {
  /** Dotted path from the root of the form, such as `mapping.title`. */
  path: string
  name: string
  kind: FieldKind
  title: string
  description: string | null
  required: boolean
  nullable: boolean
  options: string[]
  defaultValue: unknown
  example: string | null
  pattern: string | null
  minimum: number | null
  maximum: number | null
  minLength: number | null
  /** The fields of a group. */
  fields: FieldSpec[]
}

export type FormValues = Record<string, unknown>

function isObject(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function resolve(node: Json, root: Json): Json {
  const ref = node.$ref
  if (typeof ref !== 'string' || !ref.startsWith('#/')) return node
  let target: unknown = root
  for (const part of ref.slice(2).split('/')) target = isObject(target) ? target[part] : undefined
  return isObject(target) ? { ...target, ...node, $ref: undefined } : node
}

/** The schema of the value, without the `null` alternative, and whether null is allowed. */
function unwrapNullable(node: Json, root: Json): [Json, boolean] {
  const alternatives = node.anyOf ?? node.oneOf
  if (Array.isArray(alternatives)) {
    const others = alternatives.filter((option) => !(isObject(option) && option.type === 'null'))
    const nullable = others.length < alternatives.length
    if (others.length === 1 && isObject(others[0])) {
      return [{ ...resolve(others[0], root), ...without(node, ['anyOf', 'oneOf']) }, nullable]
    }
    return [node, nullable]
  }
  return [resolve(node, root), false]
}

function without(node: Json, keys: string[]): Json {
  return Object.fromEntries(Object.entries(node).filter(([key]) => !keys.includes(key)))
}

const LONG_TEXT = /(_json|^body$|^text$|^description$)/

function kindOf(name: string, node: Json): FieldKind {
  if (Array.isArray(node.enum)) return 'enum'
  switch (node.type) {
    case 'boolean':
      return 'boolean'
    case 'integer':
    case 'number':
      return 'number'
    case 'array':
      return 'list'
    case 'object':
      return isObject(node.properties) ? 'group' : 'textarea'
  }
  if (node.format === 'date') return 'date'
  return LONG_TEXT.test(name) ? 'textarea' : 'text'
}

function example(node: Json): string | null {
  const examples = node.examples
  if (!Array.isArray(examples) || examples.length === 0) return null
  const first: unknown = examples[0]
  if (Array.isArray(first)) return first.join(', ')
  return typeof first === 'string' || typeof first === 'number' ? String(first) : null
}

function numberOr(value: unknown): number | null {
  return typeof value === 'number' ? value : null
}

function humanize(name: string): string {
  const words = name.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

function fieldsOfNode(node: Json, root: Json, prefix: string): FieldSpec[] {
  const properties = isObject(node.properties) ? node.properties : {}
  const required = new Set(Array.isArray(node.required) ? (node.required as string[]) : [])
  return Object.entries(properties).flatMap(([name, raw]) => {
    if (!isObject(raw)) return []
    const [schema, nullable] = unwrapNullable(raw, root)
    const kind = kindOf(name, schema)
    const path = prefix ? `${prefix}.${name}` : name
    const items = isObject(schema.items) ? schema.items : {}
    return [
      {
        path,
        name,
        kind,
        title: typeof schema.title === 'string' ? schema.title : humanize(name),
        description: typeof schema.description === 'string' ? schema.description : null,
        required: required.has(name),
        nullable,
        options: Array.isArray(schema.enum) ? schema.enum.map(String) : [],
        defaultValue: schema.default,
        example: example(schema),
        pattern:
          typeof schema.pattern === 'string'
            ? schema.pattern
            : typeof items.pattern === 'string'
              ? items.pattern
              : null,
        minimum: numberOr(schema.minimum),
        maximum: numberOr(schema.maximum),
        minLength: numberOr(schema.minLength),
        fields: kind === 'group' ? fieldsOfNode(schema, root, path) : [],
      },
    ]
  })
}

/** The fields of a form, in the order of the schema. */
export function fieldsOf(schema: Json | undefined): FieldSpec[] {
  if (!isObject(schema)) return []
  return fieldsOfNode(schema, schema, '')
}

// --- Values -----------------------------------------------------------------

function initialValue(field: FieldSpec, current: unknown): unknown {
  const value = current === undefined ? field.defaultValue : current
  switch (field.kind) {
    case 'group':
      return initialValues(field.fields, isObject(value) ? value : {})
    case 'boolean':
      return value === true
    case 'list':
      return Array.isArray(value) ? value.map(String) : []
    case 'enum':
      // A required choice without a default starts on its first option.
      return value == null ? (field.required ? (field.options[0] ?? '') : '') : String(value)
    case 'number':
      return value == null ? '' : String(value)
    default:
      if (value == null) return ''
      return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  }
}

/** What the form shows first: the saved values, or the defaults of the schema. */
export function initialValues(fields: FieldSpec[], current: FormValues = {}): FormValues {
  return Object.fromEntries(
    fields.map((field) => [field.name, initialValue(field, current[field.name])]),
  )
}

function payloadValue(field: FieldSpec, value: unknown): [boolean, unknown] {
  switch (field.kind) {
    case 'group':
      return [true, toPayload(field.fields, isObject(value) ? value : {})]
    case 'boolean':
      return [true, value === true]
    case 'list':
      return [
        true,
        (Array.isArray(value) ? value : []).map((item) => String(item).trim()).filter(Boolean),
      ]
    case 'number': {
      const text = String(value ?? '').trim()
      if (!text) return field.nullable ? [true, null] : [false, undefined]
      return [true, Number(text)]
    }
    default: {
      const text = String(value ?? '')
      if (text.trim() === '') {
        if (field.nullable) return [true, null]
        // Left empty: the connector applies its default.
        if (!field.required) return [false, undefined]
      }
      return [true, text]
    }
  }
}

/** The values to send to the API: types restored, empty optional values left out. */
export function toPayload(fields: FieldSpec[], values: FormValues): FormValues {
  const payload: FormValues = {}
  for (const field of fields) {
    const [keep, value] = payloadValue(field, values[field.name])
    if (keep) payload[field.name] = value
  }
  return payload
}

// --- Validation ---------------------------------------------------------------

export type FieldError =
  | { key: 'required' }
  | { key: 'number' }
  | { key: 'min'; params: { min: number } }
  | { key: 'max'; params: { max: number } }
  | { key: 'minLength'; params: { count: number } }
  | { key: 'pattern'; params: { value: string } }

function matches(pattern: string, value: string): boolean {
  try {
    return new RegExp(pattern).test(value)
  } catch {
    return true
  }
}

function errorOf(field: FieldSpec, value: unknown): FieldError | null {
  switch (field.kind) {
    case 'boolean':
    case 'group':
      return null
    case 'list': {
      const items = (Array.isArray(value) ? value : []).map(String).filter((item) => item.trim())
      if (field.required && items.length === 0) return { key: 'required' }
      const wrong = field.pattern ? items.find((item) => !matches(field.pattern!, item)) : undefined
      return wrong ? { key: 'pattern', params: { value: wrong } } : null
    }
    case 'number': {
      const text = String(value ?? '').trim()
      if (!text) return field.required ? { key: 'required' } : null
      const number = Number(text)
      if (!Number.isFinite(number)) return { key: 'number' }
      if (field.minimum !== null && number < field.minimum) {
        return { key: 'min', params: { min: field.minimum } }
      }
      if (field.maximum !== null && number > field.maximum) {
        return { key: 'max', params: { max: field.maximum } }
      }
      return null
    }
    default: {
      const text = String(value ?? '')
      if (!text.trim()) return field.required ? { key: 'required' } : null
      if (field.minLength !== null && text.length < field.minLength) {
        return { key: 'minLength', params: { count: field.minLength } }
      }
      if (field.pattern && !matches(field.pattern, text)) {
        return { key: 'pattern', params: { value: text } }
      }
      return null
    }
  }
}

/** The problems of a form, by dotted path. Empty when it can be sent. */
export function validate(fields: FieldSpec[], values: FormValues): Record<string, FieldError> {
  const errors: Record<string, FieldError> = {}
  for (const field of fields) {
    const value = values[field.name]
    if (field.kind === 'group') {
      Object.assign(errors, validate(field.fields, isObject(value) ? value : {}))
      continue
    }
    const error = errorOf(field, value)
    if (error) errors[field.path] = error
  }
  return errors
}

/** Sets the value at a dotted path, returning new objects along the way. */
export function setAt(values: FormValues, path: string, value: unknown): FormValues {
  const [head, ...rest] = path.split('.') as [string, ...string[]]
  if (rest.length === 0) return { ...values, [head]: value }
  const child = isObject(values[head]) ? (values[head] as FormValues) : {}
  return { ...values, [head]: setAt(child, rest.join('.'), value) }
}

export function getAt(values: FormValues, path: string): unknown {
  let value: unknown = values
  for (const part of path.split('.')) value = isObject(value) ? value[part] : undefined
  return value
}

/** JSON with the keys of every object sorted: the database does not keep their order. */
export function stableJson(value: unknown): string {
  return JSON.stringify(value, (_, inner: unknown) =>
    isObject(inner)
      ? Object.fromEntries(Object.entries(inner).sort(([a], [b]) => a.localeCompare(b)))
      : inner,
  )
}
