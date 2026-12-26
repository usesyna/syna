import { useEditorState } from '@blocknote/react'
import {
  Bold,
  Code,
  Heading2,
  Italic,
  Link2,
  List,
  ListChecks,
  ListOrdered,
  SquareCode,
  Strikethrough,
  TextQuote,
} from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, IconButton } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { modKeyLabel } from '@/components/ui/Kbd'
import type { MessageEditor } from './schema'

const SHOWN_KEY = 'syna.composer.formatting'

/** Whether the row of formatting buttons is open: chosen once, kept in this browser. */
export function useFormatBar(initial: boolean) {
  const [shown, setShown] = useState(() => {
    try {
      const saved = localStorage.getItem(SHOWN_KEY)
      return saved === null ? initial : saved === '1'
    } catch {
      return initial
    }
  })
  const toggle = () => {
    setShown(!shown)
    try {
      localStorage.setItem(SHOWN_KEY, shown ? '0' : '1')
    } catch {
      // storage unavailable
    }
  }
  return [shown, toggle] as const
}

type Style = 'bold' | 'italic' | 'strike' | 'code'
type BlockType =
  'heading' | 'checkListItem' | 'numberedListItem' | 'bulletListItem' | 'quote' | 'codeBlock'

/** The marks of a message as buttons, each showing whether it is on where the caret is. */
export function FormatBar({
  editor,
  disabled,
  more = false,
}: {
  editor: MessageEditor
  disabled: boolean
  /** Titles and lists to tick too, for a text that is not only for messages. */
  more?: boolean
}) {
  const { t } = useTranslation('conversations')
  const active = useEditorState({
    editor,
    selector: ({ editor }) => ({
      styles: editor.getActiveStyles() as Partial<Record<Style, boolean>>,
      block: editor.getTextCursorPosition().block.type as string,
      link: Boolean(editor.getSelectedLinkUrl()),
    }),
  })
  const style = (name: Style, icon: ReactNode, shortcut?: string) => (
    <IconButton
      size="sm"
      label={t(`format.${name}`)}
      shortcut={shortcut}
      icon={icon}
      aria-pressed={Boolean(active.styles[name])}
      disabled={disabled}
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => {
        editor.focus()
        editor.toggleStyles({ [name]: true })
      }}
      className={ON}
    />
  )
  const block = (type: BlockType, icon: ReactNode) => (
    <IconButton
      size="sm"
      label={t(`format.${type}`)}
      icon={icon}
      aria-pressed={active.block === type}
      disabled={disabled}
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => {
        const blocks = editor.getSelection()?.blocks ?? [editor.getTextCursorPosition().block]
        const next = active.block === type ? 'paragraph' : type
        editor.focus()
        for (const item of blocks) {
          // Only the editors with `more` have the last two.
          const change = next === 'heading' ? { type: next, props: { level: 2 } } : { type: next }
          editor.updateBlock(item, change as never)
        }
      }}
      className={ON}
    />
  )
  return (
    <div
      role="toolbar"
      aria-label={t('format.label')}
      className="flex items-center gap-px overflow-x-auto border-b border-glass-divider px-1.5 py-1 text-fg-muted"
    >
      {style('bold', <Bold aria-hidden />, `${modKeyLabel()}B`)}
      {style('italic', <Italic aria-hidden />, `${modKeyLabel()}I`)}
      {style('strike', <Strikethrough aria-hidden />)}
      <Divider />
      <LinkButton editor={editor} active={active.link} disabled={disabled} />
      {more ? block('heading', <Heading2 aria-hidden />) : null}
      {block('bulletListItem', <List aria-hidden />)}
      {block('numberedListItem', <ListOrdered aria-hidden />)}
      {more ? block('checkListItem', <ListChecks aria-hidden />) : null}
      <Divider />
      {block('quote', <TextQuote aria-hidden />)}
      {style('code', <Code aria-hidden />, `${modKeyLabel()}E`)}
      {block('codeBlock', <SquareCode aria-hidden />)}
    </div>
  )
}

const ON = 'aria-pressed:bg-secondary-soft aria-pressed:text-secondary-text'

function Divider() {
  return <span aria-hidden className="mx-1 h-4 w-px shrink-0 bg-glass-divider" />
}

function LinkButton({
  editor,
  active,
  disabled,
}: {
  editor: MessageEditor
  active: boolean
  disabled: boolean
}) {
  const { t } = useTranslation('conversations')
  const [open, setOpen] = useState(false)
  const [url, setUrl] = useState('')
  const [text, setText] = useState('')
  const address =
    url.trim() && !/^[a-z][a-z0-9+.-]*:/i.test(url.trim()) ? `https://${url.trim()}` : url.trim()
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        if (!next) return
        setUrl(editor.getSelectedLinkUrl() ?? '')
        setText(editor.getSelectedText())
      }}
    >
      <PopoverTrigger asChild>
        <IconButton
          size="sm"
          label={t('format.link')}
          icon={<Link2 aria-hidden />}
          aria-pressed={active}
          disabled={disabled}
          className={ON}
        />
      </PopoverTrigger>
      <PopoverContent side="top" className="w-80">
        <form
          className="grid gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            event.stopPropagation()
            if (!address) return
            setOpen(false)
            editor.focus()
            editor.createLink(address, text.trim() || url.trim())
          }}
        >
          <Input
            autoFocus
            aria-label={t('format.address')}
            placeholder={t('format.addressPlaceholder')}
            value={url}
            onChange={(event) => setUrl(event.target.value)}
          />
          <Input
            aria-label={t('format.text')}
            placeholder={t('format.text')}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <Button type="submit" variant="primary" size="sm" disabled={!address}>
            {t('format.add')}
          </Button>
        </form>
      </PopoverContent>
    </Popover>
  )
}
