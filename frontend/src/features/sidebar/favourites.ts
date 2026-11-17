/*
 * A person's favourites: shortcuts at the top of their sidebar to a project, a
 * page or database, a whiteboard or a conversation. The server keeps the list in
 * its order and gives back only what the person can open now; these are the pure
 * rules the web app applies to it.
 */
import type { Schemas } from '@/api/client'
import { placeIn, stepPlacement } from './layout'
import type { Placement, Step } from './layout'

export type Favourite = Schemas['FavouriteOut']
export type FavouriteKind = Favourite['kind']

/** What a favourite points at. */
export interface FavouriteRef {
  kind: FavouriteKind
  target_id: string
}

/** One string per favourite, for lists, drag and drop and React keys. */
/**
 * Where a favourite channel lives, as its row's tooltip says it. Its project may be missing:
 * someone can read a channel without opening its project, and the channel is then named alone.
 */
export function channelPlace(project: Favourite['project'], name: string): string {
  return project ? `${project.name} / #${name}` : `#${name}`
}

export function favouriteKey(ref: FavouriteRef): string {
  return `${ref.kind}:${ref.target_id}`
}

export function refOf(key: string): FavouriteRef {
  const at = key.indexOf(':')
  return { kind: key.slice(0, at) as FavouriteKind, target_id: key.slice(at + 1) }
}

export function isFavourite(list: readonly Favourite[] | undefined, ref: FavouriteRef): boolean {
  const key = favouriteKey(ref)
  return Boolean(list?.some((item) => favouriteKey(item) === key))
}

/** A new favourite goes to the end; one already there stays where it is. */
export function withAdded(list: readonly Favourite[], item: Favourite): Favourite[] {
  return isFavourite(list, item) ? [...list] : [...list, item]
}

export function withRemoved(list: readonly Favourite[], ref: FavouriteRef): Favourite[] {
  const key = favouriteKey(ref)
  return list.filter((item) => favouriteKey(item) !== key)
}

/**
 * The list in the order of `keys`; favourites `keys` does not name follow as they
 * were (as the server does, so a favourite added meanwhile is never lost).
 */
export function inOrder(list: readonly Favourite[], keys: readonly string[]): Favourite[] {
  const byKey = new Map(list.map((item) => [favouriteKey(item), item]))
  const named = [...new Set(keys)].flatMap((key) => byKey.get(key) ?? [])
  const rest = list.filter((item) => !named.includes(item))
  return [...named, ...rest]
}

/** The keys after dropping `key` next to another one. */
export function placed(list: readonly Favourite[], key: string, placement: Placement): string[] {
  return placeIn(list.map(favouriteKey), key, placement)
}

/** The keys after one step from the menu, or null when the favourite is already there. */
export function stepped(list: readonly Favourite[], key: string, step: Step): string[] | null {
  const keys = list.map(favouriteKey)
  const placement = stepPlacement(keys, key, step)
  return placement ? placeIn(keys, key, placement) : null
}

const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'

/**
 * The thing open at `pathname` that can be a favourite: a page or database, a
 * whiteboard, a conversation, or a project (its page and every tab of it).
 * `projects` turns the project in the address into its id.
 */
export function favouriteOnScreen(
  pathname: string,
  workspace: string,
  projects: readonly { id: string; slug: string }[] | undefined,
): FavouriteRef | null {
  const base = `/w/${workspace}`
  if (!pathname.startsWith(`${base}/`)) return null
  const rest = pathname.slice(base.length)
  const conversation = new RegExp(`^/c/(${UUID})(/|$)`).exec(rest)
  if (conversation) return { kind: 'conversation', target_id: conversation[1]! }
  const inProject = /^\/p\/([^/]+)(?:\/([^/]+)(?:\/([^/]+))?)?\/?$/.exec(rest)
  if (!inProject) return null
  const [, slug, section, id] = inProject
  if (section === 'pages' && id) return { kind: 'page', target_id: id }
  if (section === 'whiteboards' && id) return { kind: 'whiteboard', target_id: id }
  if (section === 'pages' || section === 'whiteboards' || section === 'trash') return null
  const project = projects?.find((item) => item.slug === slug)
  return project ? { kind: 'project', target_id: project.id } : null
}
