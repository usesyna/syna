import {
  Columns2,
  Hash,
  Heading,
  LayoutGrid,
  List,
  ListChecks,
  StickyNote,
  Table2,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { BlockShape } from '../api'

/** The shapes a living block can take, as the menus list them, with the icon of each. */
export const BLOCK_SHAPES = {
  auto: LayoutGrid,
  list: List,
  headings: Heading,
  callouts: StickyNote,
  table: Table2,
  todos: ListChecks,
  columns: Columns2,
  numbers: Hash,
} as const satisfies Record<BlockShape, LucideIcon>

export const BLOCK_SHAPE_KEYS = Object.keys(BLOCK_SHAPES) as BlockShape[]
