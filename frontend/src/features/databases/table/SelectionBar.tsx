import { ChevronDown, Merge, PencilLine, Trash2, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/Popover'
import { InlineBulkField } from '../components/BulkField'
import {
  DateEditor,
  OptionEditor,
  MentionEditor,
  PageEditor,
  PersonEditor,
  RelationEditor,
} from '../components/editors'
import { TypeIcon } from '../components/look'
import { useCanAddRows, useDatabaseContext } from '../context'
import type { Property, Row } from '../model/types'
import { cellValue } from '../model/values'
import { MAX_MERGE, MergeDialog } from './MergeDialog'

const BULK_TYPES = new Set([
  'text',
  'number',
  'select',
  'multi_select',
  'status',
  'date',
  'checkbox',
  'url',
  'email',
  'phone',
  'place',
  'person',
  'relation',
  'page',
  'mention',
])

/** Shown while rows are selected: change a property on all of them, or move them to the trash. */
export function SelectionBar({ rows, onClear }: { rows: Row[]; onClear: () => void }) {
  const { t } = useTranslation('databases')
  const { database, actions } = useDatabaseContext()
  const canTrash = useCanAddRows()
  const [prop, setProp] = useState<Property | null>(null)
  const [value, setValue] = useState<unknown>(null)
  const [merging, setMerging] = useState(false)
  const editable = database.properties.filter((item) => BULK_TYPES.has(item.type) && !item.synced)

  function apply(display: unknown) {
    if (!prop) return
    void actions.bulkUpdate(rows, prop, display)
    setProp(null)
    setValue(null)
  }

  return (
    <div
      role="toolbar"
      aria-label={t('rows.selection', { count: rows.length })}
      className="fixed bottom-[calc(var(--space-6)+var(--bottom-inset))] left-1/2 z-40 flex -translate-x-1/2 items-center gap-1 glass rounded-lg py-1 pr-1 pl-3 text-sm motion-safe:animate-[db-rise_var(--duration-base)_var(--ease-out)]"
    >
      <span className="mr-2 font-semibold tabular-nums">
        {t('rows.selected', { count: rows.length })}
      </span>
      <Popover
        open={prop !== null}
        onOpenChange={(open) => {
          if (!open) setProp(null)
        }}
      >
        <DropdownMenu>
          <PopoverAnchor asChild>
            <DropdownMenuTrigger asChild>
              <Button size="sm" variant="ghost">
                <PencilLine aria-hidden className="size-3.5" />
                {t('rows.edit')}
                <ChevronDown aria-hidden className="size-3.5" />
              </Button>
            </DropdownMenuTrigger>
          </PopoverAnchor>
          <DropdownMenuContent align="start" side="top" className="max-h-80 overflow-y-auto">
            {editable.map((item) => (
              <DropdownMenuItem
                key={item.id}
                icon={<TypeIcon type={item.type} />}
                onSelect={() => {
                  setValue(item.type === 'checkbox' ? true : null)
                  // Opens after the menu has closed and given focus back.
                  setTimeout(() => setProp(item), 0)
                }}
              >
                {item.name}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
        <PopoverContent
          side="top"
          className="w-auto p-0"
          onKeyDown={(event) => event.stopPropagation()}
        >
          {prop ? (
            <BulkEditor
              prop={prop}
              rows={rows}
              value={value}
              onChange={(next, close) => {
                setValue(next)
                if (close) apply(next)
              }}
              onApply={() => apply(value)}
            />
          ) : null}
        </PopoverContent>
      </Popover>
      {canTrash && rows.length > 1 && rows.length <= MAX_MERGE ? (
        <Button size="sm" variant="ghost" onClick={() => setMerging(true)}>
          <Merge aria-hidden className="size-3.5" />
          {t('merge.action')}
        </Button>
      ) : null}
      {canTrash ? (
        <Button
          size="sm"
          variant="ghost"
          onClick={() => {
            void actions.trashRows(rows)
            onClear()
          }}
        >
          <Trash2 aria-hidden className="size-3.5" />
          {t('rows.trash')}
        </Button>
      ) : null}
      <IconButton label={t('rows.clearSelection')} icon={<X aria-hidden />} onClick={onClear} />
      {merging ? (
        <MergeDialog rows={rows} onClose={() => setMerging(false)} onMerged={onClear} />
      ) : null}
    </div>
  )
}

function BulkEditor({
  prop,
  rows,
  value,
  onChange,
  onApply,
}: {
  prop: Property
  rows: Row[]
  value: unknown
  onChange: (value: unknown, close?: boolean) => void
  onApply: () => void
}) {
  const { t } = useTranslation('databases')
  const editorProps = {
    prop,
    value,
    onChange: (display: unknown, options?: { close?: boolean }) =>
      onChange(display, options?.close),
    onClose: () => undefined,
  }
  const footer = (
    <div className="flex justify-end border-t border-border p-2">
      <Button size="sm" variant="primary" onClick={onApply}>
        {t('rows.applyToAll')}
      </Button>
    </div>
  )
  switch (prop.type) {
    case 'select':
    case 'status':
      return (
        <OptionEditor
          {...editorProps}
          rows={rows.map((row) => ({ id: row.id, value: cellValue(row, prop) }))}
        />
      )
    case 'multi_select':
      return (
        <div>
          <OptionEditor {...editorProps} />
          {footer}
        </div>
      )
    case 'person':
      return (
        <div>
          <PersonEditor {...editorProps} />
          {footer}
        </div>
      )
    case 'relation':
      return (
        <div>
          <RelationEditor {...editorProps} />
          {footer}
        </div>
      )
    case 'page':
      return (
        <div>
          <PageEditor {...editorProps} />
          {footer}
        </div>
      )
    case 'mention':
      return (
        <div>
          <MentionEditor {...editorProps} />
          {footer}
        </div>
      )
    case 'date':
      return <DateEditor {...editorProps} />
    default:
      return <InlineBulkField prop={prop} onApply={(next) => onChange(next, true)} />
  }
}
