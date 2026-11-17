import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Dialog, DialogBody, DialogContent, DialogHeader } from '@/components/ui/Dialog'
import { ServiceNotice } from '@/features/notices/ServiceNotice'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { useDetachLivingBlock, useLivingBlocks } from '../api'
import { InstructionEditor } from './InstructionEditor'
import { openBlockDialog, setBlockUi, useBlockDialog } from './uiState'

/** Editing what a block answers and turning it into text: asked here, outside the document. */
export function LivingBlockDialogs({ pageId }: { pageId: string }) {
  const { t } = useTranslation('automations')
  const notify = useToast()
  const workspace = useCurrentWorkspace()
  const dialog = useBlockDialog()
  const blocks = useLivingBlocks(pageId)
  const detach = useDetachLivingBlock(pageId)
  const info = dialog ? blocks.data?.find((item) => item.rule_id === dialog.ruleId) : undefined
  const close = (open: boolean) => {
    if (!open) {
      openBlockDialog(null)
      detach.reset()
    }
  }
  return (
    <>
      <Dialog open={dialog?.kind === 'edit'} onOpenChange={close}>
        <DialogContent className="w-120">
          <DialogHeader title={t('block.editInstruction')} />
          <DialogBody className="space-y-4">
            <ServiceNotice kind="model.living" workspace={workspace} />
            {dialog && info ? (
              <InstructionEditor
                ruleId={dialog.ruleId}
                instruction={info.instruction ?? ''}
                onDone={(changed) => {
                  if (changed) {
                    setBlockUi(dialog.ruleId, { refresh: { at: Date.now(), from: '' } })
                  }
                  openBlockDialog(null)
                }}
              />
            ) : null}
          </DialogBody>
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={dialog?.kind === 'detach'}
        onOpenChange={close}
        title={t('block.detachTitle')}
        confirmLabel={t('block.detachConfirm')}
        pending={detach.isPending}
        error={detach.error}
        onConfirm={() =>
          dialog &&
          detach.mutate(dialog.ruleId, {
            onSuccess: () => {
              openBlockDialog(null)
              notify({ title: t('block.detached') })
            },
          })
        }
      >
        <p>{info?.action === 'digest' ? t('block.detachBodyDigest') : t('block.detachBody')}</p>
      </ConfirmDialog>
    </>
  )
}
