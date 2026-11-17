import { useState } from 'react'
import type { ReactNode } from 'react'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { rememberEmoji } from './data'
import { EmojiGrid } from './EmojiGrid'

interface EmojiPickerProps {
  onPick: (value: string) => void
  children: ReactNode
  open?: boolean
  onOpenChange?: (open: boolean) => void
  side?: 'top' | 'bottom' | 'left' | 'right'
  align?: 'start' | 'center' | 'end'
  /** Only standard emoji, without the custom ones of the workspace. */
  standardOnly?: boolean
}

/** Chooses an emoji: search in the language of the interface, recent ones first. */
export function EmojiPicker({
  onPick,
  children,
  open,
  onOpenChange,
  side = 'top',
  align = 'end',
  standardOnly = false,
}: EmojiPickerProps) {
  const [ownOpen, setOwnOpen] = useState(false)
  const isOpen = open ?? ownOpen
  const setOpen = onOpenChange ?? setOwnOpen
  return (
    <Popover open={isOpen} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent
        side={side}
        align={align}
        className="w-[min(22rem,calc(100vw-1rem))] p-0"
        onCloseAutoFocus={(event) => event.preventDefault()}
      >
        {isOpen ? (
          <EmojiGrid
            standardOnly={standardOnly}
            onPick={(value) => {
              rememberEmoji(value)
              onPick(value)
              setOpen(false)
            }}
          />
        ) : null}
      </PopoverContent>
    </Popover>
  )
}
