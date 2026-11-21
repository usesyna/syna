import { BlockNoteSchema, defaultBlockSpecs, defaultInlineContentSpecs } from '@blocknote/core'
import { withMultiColumn } from '@blocknote/xl-multi-column'
import { commentAnchors } from '@/features/comments/anchor'
import { livingBlockSpec } from '@/features/automations/living/LivingBlock'
import { databaseViewBlockSpec } from '@/features/embeds/DatabaseViewBlock'
import { whiteboardBlockSpec } from '@/features/embeds/WhiteboardBlock'
import { calloutBlock } from './CalloutBlock'
import { childPagesBlockSpec } from './ChildPagesBlock'
import { memoryCitation, pageMention } from './ReferenceChips'
import { writingAnswerBlock } from './WritingAnswerBlock'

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
 * `memoryCitation` and `pageMention` are the inline references the server
 * reads (backend pages/document.py): they keep only an id, and show what the
 * reader may see of their target (see ReferenceChips). The "@" menu that
 * inserts them is ReferenceMenu.
 *
 * `childPages` lists the sub-pages of the page in its body (see ChildPagesBlock).
 *
 * `columnList` and `column` lay blocks out side by side (see columns.tsx). Every
 * editor and renderer of a page uses this one schema, so all of them know columns.
 */
export const pageSchema = withMultiColumn(
  BlockNoteSchema.create({
    blockSpecs: {
      ...textBlocks,
      callout: calloutBlock(),
      // The sub-pages of the page, read for each reader: the block stores nothing.
      childPages: childPagesBlockSpec(),
      livingBlock: livingBlockSpec(),
      writingAnswer: writingAnswerBlock(),
      // A whiteboard or a database shown in the page, by id (see features/embeds).
      whiteboard: whiteboardBlockSpec(),
      databaseView: databaseViewBlockSpec(),
    },
    inlineContentSpecs: { ...defaultInlineContentSpecs, memoryCitation, pageMention },
  }),
)

export type PageEditor = typeof pageSchema.BlockNoteEditor
export type PageBlock = typeof pageSchema.PartialBlock

/** Editor extensions every editor of a page needs, such as the marks of its shared document. */
export const pageExtensions = [commentAnchors]
