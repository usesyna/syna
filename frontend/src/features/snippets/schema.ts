import { BlockNoteSchema, defaultBlockSpecs } from '@blocknote/core'

const {
  paragraph,
  heading,
  bulletListItem,
  numberedListItem,
  checkListItem,
  quote,
  codeBlock,
  table,
  divider,
} = defaultBlockSpecs

/** What Markdown can hold and both pages and messages can show. */
export const snippetSchema = BlockNoteSchema.create({
  blockSpecs: {
    paragraph,
    heading,
    bulletListItem,
    numberedListItem,
    checkListItem,
    quote,
    codeBlock,
    table,
    divider,
  },
})
