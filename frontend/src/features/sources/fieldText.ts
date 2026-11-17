import en from './fields/en.json'
import it from './fields/it.json'

/*
 * Connectors describe their fields in English. For the first-party ones the
 * words are kept here in both languages; any other connector shows its own.
 */

interface Text {
  title: string
  help: string
}

interface ActionText extends Text {
  fields: Record<string, Text>
}

interface ConnectorText {
  config: Record<string, Text>
  secrets: Record<string, Text>
  actions: Record<string, ActionText>
}

const TEXTS: Record<string, Record<string, ConnectorText>> = { en, it }

function connectorText(language: string, connector: string): ConnectorText | undefined {
  const texts = TEXTS[language.slice(0, 2)] ?? TEXTS.en
  return texts?.[connector]
}

export type FieldScope =
  { kind: 'config' } | { kind: 'secrets' } | { kind: 'action'; action: string }

/** The title and help of a field, in the language of the interface when known. */
export function fieldText(
  language: string,
  connector: string,
  scope: FieldScope,
  path: string,
  fallback: { title: string; help: string | null },
): { title: string; help: string | null } {
  const text = connectorText(language, connector)
  const entry =
    scope.kind === 'action'
      ? text?.actions[scope.action]?.fields[path]
      : scope.kind === 'config'
        ? text?.config[path]
        : text?.secrets[path]
  if (!entry) return fallback
  return { title: entry.title || fallback.title, help: entry.help || fallback.help }
}

/** The title and description of an action. */
export function actionText(
  language: string,
  connector: string,
  action: { name: string; description: string },
): Text {
  const entry = connectorText(language, connector)?.actions[action.name]
  const title = action.name.replace(/_/g, ' ')
  return {
    title: entry?.title || title.charAt(0).toUpperCase() + title.slice(1),
    help: entry?.help || action.description,
  }
}
