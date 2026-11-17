/**
 * Cards on a whiteboard: an Excalidraw `embeddable` element that stands for a
 * page, a database or another whiteboard. The layout is the server's (backend
 * whiteboards/document.py): the element carries the kind and id of its target
 * and the app's own path to it, never its title, since every reader of the
 * board reads the same scene.
 *
 *   { type: 'embeddable', link: '/pages/<id>', customData: { syna: { kind, id } } }
 *
 * Nothing here touches Excalidraw or the network, so it can be tested alone.
 */

export type CardKind = 'page' | 'database' | 'whiteboard'

export interface CardTarget {
  kind: CardKind
  id: string
}

const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const CARD_LINK = new RegExp(`^/(pages|whiteboards)/(${UUID})$`, 'i')
// The app's addresses of a page or a whiteboard: the full one, and the short link.
const APP_PATH = new RegExp(`^(?:/w/[^/]+/p/[^/]+)?/(pages|whiteboards)/(${UUID})/?$`, 'i')

/** The app's own path to a target, without workspace or project: nothing the scene should hold. */
export function cardLink({ kind, id }: CardTarget): string {
  return kind === 'whiteboard' ? `/whiteboards/${id}` : `/pages/${id}`
}

/** Whether a link is the path of a card: the only embeds a board shows. */
export function isCardLink(link: string): boolean {
  return CARD_LINK.test(link.trim())
}

interface ElementLike {
  type?: string
  link?: string | null
  isDeleted?: boolean
  customData?: Record<string, unknown> | null
}

/** The target of an element when it is a card, as the server reads it; null otherwise. */
export function cardOf(element: ElementLike): CardTarget | null {
  if (element.type !== 'embeddable' || element.isDeleted) return null
  const data = element.customData?.syna as { kind?: unknown; id?: unknown } | undefined
  if (!data || typeof data.id !== 'string' || typeof element.link !== 'string') return null
  const kind = data.kind
  if (kind !== 'page' && kind !== 'database' && kind !== 'whiteboard') return null
  const id = data.id.toLowerCase()
  if (!new RegExp(`^${UUID}$`).test(id)) return null
  return element.link.trim() === cardLink({ kind, id }) ? { kind, id } : null
}

/**
 * A link to a page or a whiteboard of this app, as pasted: the full address,
 * the short link or a path. Another origin is never a card. A database is a
 * page here; its kind is learned when it is read.
 */
export function parseAppLink(text: string, origin: string): CardTarget | null {
  let url: URL
  try {
    url = new URL(text.trim(), origin)
  } catch {
    return null
  }
  if (url.origin !== origin) return null
  const match = APP_PATH.exec(url.pathname)
  if (!match) return null
  return { kind: match[1] === 'whiteboards' ? 'whiteboard' : 'page', id: match[2]!.toLowerCase() }
}

/** The targets of a paste made only of app links, one per line; null when it is anything else. */
export function parsePastedLinks(text: string, origin: string): CardTarget[] | null {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  if (lines.length === 0) return null
  const targets = lines.map((line) => parseAppLink(line, origin))
  return targets.every((target): target is CardTarget => target !== null) ? targets : null
}
