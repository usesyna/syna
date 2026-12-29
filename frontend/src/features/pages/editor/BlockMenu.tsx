import { SideMenuExtension } from '@blocknote/core/extensions'
import {
  BlockColorsItem,
  DragHandleMenu,
  RemoveBlockItem,
  SideMenu,
  SideMenuController,
  useBlockNoteEditor,
  useComponentsContext,
  useDictionary,
  useExtensionState,
  usePortalElement,
} from '@blocknote/react'
import type { SideMenuProps } from '@blocknote/react'
import { useQueryClient } from '@tanstack/react-query'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { viewForCopiedBlock } from '@/features/databases/api'
import { useToast } from '@/lib/toast'
import { useReferences } from './references'
import type { PageBlock, PageEditor } from './schema'

type AnyBlock = PageEditor['document'][number]

function usePageEditor(): PageEditor {
  return useBlockNoteEditor() as unknown as PageEditor
}

/** The block the side menu is open on. */
function useMenuBlock(): AnyBlock | undefined {
  const editor = usePageEditor()
  const id = useExtensionState(SideMenuExtension, {
    editor,
    selector: (state) => state?.blockId,
  }) as string | undefined
  return id === undefined ? undefined : (editor.getBlock(id) as AnyBlock | undefined)
}

/**
 * A copy without ids, so that the editor gives it new ones. A database block that shows a
 * view of its own gets a copy of that view (`viewFor`): the view belongs to one block.
 */
async function copyOf(
  block: AnyBlock,
  viewFor: (databaseId: string, viewId: string) => Promise<string>,
): Promise<PageBlock> {
  const props =
    block.type === 'databaseView'
      ? { ...block.props, viewId: await viewFor(block.props.databaseId, block.props.viewId) }
      : block.props
  return {
    type: block.type,
    props,
    content: block.content,
    children: await Promise.all(block.children.map((child) => copyOf(child, viewFor))),
  } as PageBlock
}

function DuplicateItem({ children }: { children: ReactNode }) {
  const Components = useComponentsContext()!
  const editor = usePageEditor()
  const block = useMenuBlock()
  const references = useReferences()
  const queryClient = useQueryClient()
  const notify = useToast()
  const { t } = useTranslation('pages')
  if (!block) return null
  const pageId = references?.pageId
  const duplicate = async () => {
    try {
      const copy = await copyOf(block, (databaseId, viewId) =>
        pageId
          ? viewForCopiedBlock(queryClient, databaseId, viewId, pageId)
          : Promise.resolve(viewId),
      )
      editor.insertBlocks([copy], block, 'after')
    } catch (error) {
      notify({
        tone: 'error',
        title: t('editor.duplicateFailed'),
        description: errorMessage(error),
      })
    }
  }
  return (
    <Components.Generic.Menu.Item className="bn-menu-item" onClick={() => void duplicate()}>
      {children}
    </Components.Generic.Menu.Item>
  )
}

/** Blocks that hold a line of text can become any other such block. */
const TEXT_BLOCKS = new Set([
  'paragraph',
  'heading',
  'quote',
  'bulletListItem',
  'numberedListItem',
  'checkListItem',
  'toggleListItem',
  'codeBlock',
  'callout',
])

function TurnIntoItem({ children }: { children: ReactNode }) {
  const Components = useComponentsContext()!
  const editor = usePageEditor()
  const dictionary = useDictionary()
  const portal = usePortalElement()
  const { t } = useTranslation('pages')
  const block = useMenuBlock()
  if (!block || !TEXT_BLOCKS.has(block.type)) return null
  const menu = dictionary.slash_menu
  const targets: { label: string; type: string; props?: Record<string, unknown> }[] = [
    { label: menu.paragraph.title, type: 'paragraph' },
    { label: menu.heading.title, type: 'heading', props: { level: 1 } },
    { label: menu.heading_2.title, type: 'heading', props: { level: 2 } },
    { label: menu.heading_3.title, type: 'heading', props: { level: 3 } },
    { label: menu.bullet_list.title, type: 'bulletListItem' },
    { label: menu.numbered_list.title, type: 'numberedListItem' },
    { label: menu.check_list.title, type: 'checkListItem' },
    { label: menu.toggle_list.title, type: 'toggleListItem' },
    { label: menu.quote.title, type: 'quote' },
    { label: t('editor.callout'), type: 'callout' },
    { label: menu.code_block.title, type: 'codeBlock' },
  ]
  return (
    <Components.Generic.Menu.Root position="right" sub portalElement={portal}>
      <Components.Generic.Menu.Trigger sub>
        <Components.Generic.Menu.Item className="bn-menu-item" subTrigger>
          {children}
        </Components.Generic.Menu.Item>
      </Components.Generic.Menu.Trigger>
      <Components.Generic.Menu.Dropdown sub className="bn-menu-dropdown">
        {targets.map((target) => {
          const current =
            block.type === target.type &&
            (target.props?.level === undefined ||
              ('level' in block.props && block.props.level === target.props.level))
          return (
            <Components.Generic.Menu.Item
              key={target.label}
              className="bn-menu-item"
              checked={current}
              onClick={() =>
                editor.updateBlock(block, {
                  type: target.type,
                  props: target.props ?? {},
                } as PageBlock)
              }
            >
              {target.label}
            </Components.Generic.Menu.Item>
          )
        })}
      </Components.Generic.Menu.Dropdown>
    </Components.Generic.Menu.Root>
  )
}

function PageDragHandleMenu() {
  const { t } = useTranslation('pages')
  const dictionary = useDictionary()
  return (
    <DragHandleMenu>
      <TurnIntoItem>{t('editor.turnInto')}</TurnIntoItem>
      <DuplicateItem>{t('editor.duplicate')}</DuplicateItem>
      <BlockColorsItem>{dictionary.drag_handle.colors_menuitem}</BlockColorsItem>
      <RemoveBlockItem>{dictionary.drag_handle.delete_menuitem}</RemoveBlockItem>
    </DragHandleMenu>
  )
}

function PageSideMenu(props: SideMenuProps) {
  return <SideMenu {...props} dragHandleMenu={PageDragHandleMenu} />
}

const headingSideMenuPosition = {
  useFloatingOptions: {
    middleware: [
      {
        name: 'alignWithHeading',
        fn({ elements: { reference }, rects, y }) {
          const block = reference instanceof Element ? reference : reference.contextElement
          const heading = block?.querySelector('[data-content-type="heading"] > .bn-inline-content')
          if (!heading) return {}

          const lineTop =
            heading.getBoundingClientRect().top - reference.getBoundingClientRect().top
          const lineHeight = parseFloat(getComputedStyle(heading).lineHeight)
          return { y: y + lineTop + (lineHeight - rects.floating.height) / 2 }
        },
      },
    ],
  },
} satisfies ComponentProps<typeof SideMenuController>['floatingUIOptions']

/** The drag handle of every block, with its menu: turn into, duplicate, colours, delete. */
export function BlockSideMenu() {
  const block = useMenuBlock()
  return (
    <SideMenuController
      sideMenu={PageSideMenu}
      floatingUIOptions={block?.type === 'heading' ? headingSideMenuPosition : undefined}
    />
  )
}
