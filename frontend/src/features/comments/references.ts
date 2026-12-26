import type { TFunction } from 'i18next'
import type { CommentReferences } from './api'
import type { ReferenceKind } from './body'

/** What a reference in a comment reads as for the current person; never a hidden title. */
export function referenceLabel(
  references: CommentReferences,
  kind: ReferenceKind,
  id: string,
  t: TFunction<'comments'>,
): string {
  if (kind === 'userMention') {
    const user = references.users.find((item) => item.id === id)
    // Who may not see the invitations reads no address.
    if (user?.invited === 'invited') return t('body.invited')
    return user?.name ?? t('body.someone')
  }
  if (kind === 'pageMention') {
    const page = references.pages.find((item) => item.page_id === id)
    if (page?.state === 'available') return page.title || t('body.untitled')
    return page?.state === 'removed' ? t('body.removedPage') : t('body.restrictedPage')
  }
  const cited = references.items.find((item) => item.item_id === id)?.item
  if (cited?.state === 'available') return cited.title || t('body.untitled')
  return cited?.state === 'removed' ? t('body.removedMemory') : t('body.restrictedMemory')
}
