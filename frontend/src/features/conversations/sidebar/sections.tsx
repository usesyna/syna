import { FolderInput, FolderMinus, FolderPlus, Pencil, Trash2 } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import {
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from '@/components/ui/DropdownMenu'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { useSidebarArrangement } from '@/features/sidebar/context'
import { MAX_CONVERSATION_SECTIONS, putInSection } from '@/features/sidebar/layout'
import type { ConversationSection } from '@/features/sidebar/layout'

/** What the dialog of a section names: a new one, with its first conversation, or an old one. */
export type SectionDraft = { conversation?: string } | { section: ConversationSection }

const SECTION_NAME_LENGTH = 60

/** The sections of the person, in the order the sidebar shows them. */
function useSections() {
  const arranging = useSidebarArrangement()
  const sections = arranging?.arrangement.layout.conversation_sections ?? []
  const order = arranging?.arrangement.conversationGroups.order ?? []
  return {
    arranging,
    sections: [...sections].sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id)),
  }
}

/** In the menu of a conversation: the section it goes in, a new one, or none. */
export function MoveToSection({
  id,
  name,
  onNew,
}: {
  id: string
  name: string
  onNew: () => void
}) {
  const { t } = useTranslation('conversations')
  const { arranging, sections } = useSections()
  if (!arranging) return null
  const current = sections.find((section) => section.ids.includes(id))
  const put = (section: ConversationSection | null) =>
    arranging.saveSections(
      (all) => putInSection(all, id, section?.id ?? null),
      section
        ? t('sections.moved', { name, section: section.name })
        : t('sections.takenOut', { name }),
    )
  return (
    <DropdownMenuSub>
      <DropdownMenuSubTrigger icon={<FolderInput aria-hidden />}>
        {t('sections.move')}
      </DropdownMenuSubTrigger>
      <DropdownMenuSubContent className="max-w-64 min-w-48">
        {sections
          .filter((section) => section !== current)
          .map((section) => (
            <DropdownMenuItem key={section.id} onSelect={() => put(section)}>
              {section.name}
            </DropdownMenuItem>
          ))}
        {sections.some((section) => section !== current) ? <DropdownMenuSeparator /> : null}
        <DropdownMenuItem
          icon={<FolderPlus aria-hidden />}
          disabled={sections.length >= MAX_CONVERSATION_SECTIONS}
          onSelect={onNew}
        >
          {t('sections.new')}
        </DropdownMenuItem>
        {current ? (
          <DropdownMenuItem icon={<FolderMinus aria-hidden />} onSelect={() => put(null)}>
            {t('sections.takeOut', { section: current.name })}
          </DropdownMenuItem>
        ) : null}
      </DropdownMenuSubContent>
    </DropdownMenuSub>
  )
}

/** In the menu of a section: its name, and taking it away (its conversations go back). */
export function SectionItems({
  section,
  onRename,
}: {
  section: ConversationSection
  onRename: () => void
}) {
  const { t } = useTranslation('conversations')
  const arranging = useSidebarArrangement()
  return (
    <>
      <DropdownMenuSeparator />
      <DropdownMenuItem icon={<Pencil aria-hidden />} onSelect={onRename}>
        {t('sections.rename')}
      </DropdownMenuItem>
      <DropdownMenuItem
        icon={<Trash2 aria-hidden />}
        onSelect={() =>
          arranging?.saveSections(
            (all) => all.filter((item) => item.id !== section.id),
            t('sections.removed', { section: section.name }),
          )
        }
      >
        {t('sections.remove')}
      </DropdownMenuItem>
    </>
  )
}

export function SectionDialog({ draft, onClose }: { draft: SectionDraft; onClose: () => void }) {
  const { t } = useTranslation('conversations')
  const arranging = useSidebarArrangement()
  const input = useRef<HTMLInputElement>(null)
  const old = 'section' in draft ? draft.section : null
  const [name, setName] = useState(old?.name ?? '')
  const trimmed = name.trim()

  function save() {
    if (!trimmed) return
    if (old) {
      arranging?.saveSections(
        (all) => all.map((item) => (item.id === old.id ? { ...item, name: trimmed } : item)),
        t('sections.renamed'),
      )
    } else {
      const id = `section.${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`
      const first = 'conversation' in draft ? draft.conversation : undefined
      arranging?.saveSections(
        (all) => {
          const added = [...all, { id, name: trimmed, ids: [] }]
          return first ? putInSection(added, first, id) : added
        },
        t('sections.created', { section: trimmed }),
      )
    }
    onClose()
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent
        aria-describedby={undefined}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          input.current?.focus()
          input.current?.select()
        }}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault()
            save()
          }}
        >
          <DialogHeader title={t(old ? 'sections.rename' : 'sections.newTitle')} />
          <DialogBody>
            <FormField label={t('sections.name')} help={t('sections.onlyYours')}>
              <Input
                ref={input}
                value={name}
                maxLength={SECTION_NAME_LENGTH}
                autoComplete="off"
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button>{t('sections.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" disabled={!trimmed || trimmed === old?.name}>
              {t(old ? 'sections.save' : 'sections.create')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
