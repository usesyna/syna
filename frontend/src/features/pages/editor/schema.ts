import { BlockNoteSchema, defaultBlockSpecs, defaultInlineContentSpecs } from '@blocknote/core'
import { calloutBlock } from './CalloutBlock'

// Images go to the project's attachments at the level of the page. Video, audio
// and generic files are left out until pages have a place to show them.
const {
  paragraph,
  heading,
  quote,
  bulletListItem,
  numberedListItem,
  checkListItem,
  toggleListItem,
  codeBlock,
  table,
  divider,
  image,
} = defaultBlockSpecs
const textBlocks = {
  paragraph,
  heading,
  quote,
  bulletListItem,
  numberedListItem,
  checkListItem,
  toggleListItem,
  codeBlock,
  table,
  divider,
  image,
}

/*
 * The blocks and inline content a page can hold.
 *
 * Inline memory citations plug in here: add their inline content spec next to
 * the defaults (for example `memory: memoryMention`, rendering a Citation chip
 * with its preview), and register the "@" menu that inserts them in
 * `suggestionMenus.ts`. Nothing else in the editor needs to change, and the
 * server keeps unknown inline nodes as they are.
 */
export const pageSchema = BlockNoteSchema.create({
  blockSpecs: { ...textBlocks, callout: calloutBlock() },
  inlineContentSpecs: { ...defaultInlineContentSpecs },
})

export type PageEditor = typeof pageSchema.BlockNoteEditor
export type PageBlock = typeof pageSchema.PartialBlock
