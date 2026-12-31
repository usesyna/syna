import { useState } from 'react'
import type { ReactNode } from 'react'
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/Popover'
import type { FileValue, Property } from '../model/types'
import {
  DateEditor,
  FilesEditor,
  INLINE_TYPES,
  InlineEditor,
  OptionEditor,
  MentionEditor,
  PageEditor,
  PersonEditor,
  RelationEditor,
} from './editors'
import type { Direction, EditorProps } from './editors'
import { PlaceEditor } from './PlaceEditor'

interface CellEditorProps extends EditorProps {
  rowLevel: number
  /** The row the files are uploaded to, or the database for a template. */
  pageId: string
  tableRow?: number
  tableCol?: number
  savedDraft?: string
  onDraftChange?: (draft: string) => void
  isDraftMoving?: () => boolean
  phone?: boolean
  onFilesUploaded?: (added: FileValue[]) => void
  /** Where focus goes once the editor closes: the grid, a card. */
  onRestoreFocus?: () => void
}

export function isInlineType(prop: Property): boolean {
  return INLINE_TYPES.has(prop.type)
}

/**
 * The editor of one cell. Text-like values are typed in the cell itself;
 * the others open a picker anchored on it.
 */
export function CellEditor(props: CellEditorProps) {
  const {
    prop,
    onClose,
    onRestoreFocus,
    rowLevel,
    pageId,
    tableRow,
    tableCol,
    savedDraft,
    onDraftChange,
    isDraftMoving,
    phone,
    onFilesUploaded,
    ...rest
  } = props
  const [interacted, setInteracted] = useState(false)
  if (isInlineType(prop))
    return (
      <InlineEditor
        prop={prop}
        onClose={onClose}
        tableRow={tableRow}
        tableCol={tableCol}
        savedDraft={savedDraft}
        onDraftChange={onDraftChange}
        isDraftMoving={isDraftMoving}
        phone={phone}
        {...rest}
      />
    )
  let editor: ReactNode
  switch (prop.type) {
    case 'select':
    case 'multi_select':
    case 'status':
      editor = (
        <OptionEditor
          prop={prop}
          onClose={onClose}
          rows={[{ id: pageId, value: rest.value }]}
          {...rest}
        />
      )
      break
    case 'date':
      editor = <DateEditor prop={prop} onClose={onClose} {...rest} />
      break
    case 'person':
      editor = <PersonEditor prop={prop} onClose={onClose} {...rest} />
      break
    case 'relation':
      editor = <RelationEditor prop={prop} onClose={onClose} {...rest} />
      break
    case 'page':
      editor = <PageEditor prop={prop} onClose={onClose} {...rest} />
      break
    case 'mention':
      editor = <MentionEditor prop={prop} onClose={onClose} {...rest} />
      break
    case 'place':
      editor = <PlaceEditor prop={prop} onClose={onClose} {...rest} />
      break
    case 'files':
      editor = (
        <FilesEditor
          prop={prop}
          onClose={onClose}
          rowLevel={rowLevel}
          pageId={pageId}
          onFilesUploaded={onFilesUploaded}
          {...rest}
        />
      )
      break
    default:
      return null
  }
  return (
    <Popover
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <PopoverAnchor asChild>
        <span aria-hidden className="pointer-events-none absolute inset-0" />
      </PopoverAnchor>
      <PopoverContent
        className="w-auto p-0"
        sideOffset={2}
        data-grid-clipboard={tableRow !== undefined && !interacted && rest.initial === undefined}
        onPointerDownCapture={() => setInteracted(true)}
        onChangeCapture={() => setInteracted(true)}
        onKeyDownCapture={(event) => {
          if (
            !event.metaKey &&
            !event.ctrlKey &&
            !['Control', 'Meta', 'Shift', 'Alt'].includes(event.key)
          ) {
            setInteracted(true)
          }
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          onRestoreFocus?.()
        }}
        onKeyDown={(event) => {
          // Keys handled in the picker never reach the grid underneath.
          event.stopPropagation()
          if (event.key === 'Escape') {
            event.preventDefault()
            onClose()
          }
        }}
      >
        {editor}
      </PopoverContent>
    </Popover>
  )
}

export type { Direction }
