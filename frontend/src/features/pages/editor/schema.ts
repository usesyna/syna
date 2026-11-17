import { BlockNoteSchema, defaultBlockSpecs, defaultInlineContentSpecs } from '@blocknote/core'
import { calloutBlock } from './CalloutBlock'

// Media blocks (image, video, audio, file) are left out: they need somewhere to
// upload files, which pages do not have yet.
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
