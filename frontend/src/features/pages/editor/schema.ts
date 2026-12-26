import { BlockNoteSchema, defaultBlockSpecs, defaultInlineContentSpecs } from '@blocknote/core'
import { withMultiColumn } from '@blocknote/xl-multi-column'
import { commentAnchors } from '@/features/comments/anchorExtension'
import { livingBlockSpec } from '@/features/automations/living/LivingBlock'
import { databaseFilterBlockSpec } from '@/features/embeds/DatabaseFilterBlock'
import { databaseViewBlockSpec } from '@/features/embeds/DatabaseViewBlock'
import { htmlPageBlockSpec } from '@/features/embeds/HtmlPageBlock'
import { whiteboardBlockSpec } from '@/features/embeds/WhiteboardBlock'
import { syncedBlockSpec } from '@/features/syncedBlocks/SyncedBlock'
import { calloutBlock } from './CalloutBlock'
import { childPagesBlockSpec } from './ChildPagesBlock'
import { mathBlockSpec } from './MathBlock'
import { breadcrumbBlockSpec, tableOfContentsBlockSpec } from './OutlineBlocks'
import { bookmarkBlockSpec, embedBlockSpec } from './WebBlocks'
import { buttonBlockSpec } from './ButtonBlock'
import { tabBlockSpec, tabKeys, tabsBlockSpec } from './TabsBlock'
import { dateMention } from './DateMention'
import { filePreviewKeys, pageFileBlockSpec } from './PageFileBlock'
import { memoryCitation, pageMention, userMention } from './referenceSpecs'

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
  video,
  audio,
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
  video,
  audio,
  file: pageFileBlockSpec,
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
      // Drawn from the page around them: its headings, and the pages above it.
      tableOfContents: tableOfContentsBlockSpec(),
      breadcrumb: breadcrumbBlockSpec(),
      // A page of the web, in a frame or as a card, and a formula in LaTeX.
      embed: embedBlockSpec(),
      bookmark: bookmarkBlockSpec(),
      math: mathBlockSpec(),
      button: buttonBlockSpec(),
      // Tabs hold `tab` blocks, each with the blocks it shows.
      tabs: tabsBlockSpec(),
      tab: tabBlockSpec(),
      livingBlock: livingBlockSpec(),
      // A whiteboard or a database shown in the page, by id (see features/embeds).
      whiteboard: whiteboardBlockSpec(),
      htmlPage: htmlPageBlockSpec(),
      databaseView: databaseViewBlockSpec(),
      // One filter for every database view in the page.
      databaseFilter: databaseFilterBlockSpec(),
      // A synced block, by id: its content is read for each reader (see features/syncedBlocks).
      syncedBlock: syncedBlockSpec(),
    },
    inlineContentSpecs: {
      ...defaultInlineContentSpecs,
      memoryCitation,
      pageMention,
      userMention,
      dateMention,
    },
  }),
)

export type PageEditor = typeof pageSchema.BlockNoteEditor
export type PageBlock = typeof pageSchema.PartialBlock

/** Editor extensions every editor of a page needs, such as the marks of its shared document. */
export const pageExtensions = [commentAnchors, filePreviewKeys, tabKeys]
