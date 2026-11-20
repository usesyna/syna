import { FilePlus2, Lightbulb, ListPlus, SquareCheckBig } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { useWorkspaceDatabases } from '@/features/databases/api'
import { useToast } from '@/lib/toast'
import { useAnswerAction } from './api'
import { focusProposalWhenShown } from './ProposalCard'
import type { AnswerAction, AskTurn } from './api'

export interface AnswerActionsTarget {
  workspaceId: string
  /** Where a page or a fact goes unless the person moves it: the conversation's project. */
  projectId: string | undefined
}

/**
 * Save an answer as a page, create a task from it or add it as a fact. Each one is a
 * proposal, shown under the answer to look at and confirm: nothing is written before.
 */
export function AnswerActions({ turn, target }: { turn: AskTurn; target: AnswerActionsTarget }) {
  const { t } = useTranslation('ask')
  const notify = useToast()
  const [open, setOpen] = useState(false)
  const action = useAnswerAction(turn.conversation_id, turn.id)
  const databases = useWorkspaceDatabases(target.workspaceId, open)
  // A fact lives with the memory items the answer cites; without any, in the project.
  const evidence = turn.sources.some(
    (source) => source.state === 'available' && source.item_id && source.kind !== 'fact',
  )

  // Once one is chosen the keyboard goes to its proposal, not back to the menu's button.
  const chosen = useRef(false)

  const run = (body: AnswerAction) => {
    chosen.current = true
    action.mutate(body, {
      onSuccess: (proposal) => {
        // The keyboard follows to the proposal, where it is confirmed.
        focusProposalWhenShown(proposal.id)
      },
      onError: (error) =>
        notify({ tone: 'error', title: t('answerActions.failed'), description: refusal(error) }),
    })
  }

  const refusal = (error: unknown) => {
    if (isApiError(error) && error.code === 'ask.answer_unavailable') {
      return t('answerActions.unavailable')
    }
    if (isApiError(error) && error.code === 'ask.answer_provenance_unknown') {
      return t('answerActions.provenanceUnknown')
    }
    if (isApiError(error) && error.code === 'ask.action_refused') return t('answerActions.refused')
    return errorMessage(error)
  }

  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <IconButton
          size="xs"
          label={t('answerActions.label')}
          aria-busy={action.isPending || undefined}
          icon={<ListPlus aria-hidden className={iconSm} />}
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        onCloseAutoFocus={(event) => {
          if (chosen.current) event.preventDefault()
          chosen.current = false
        }}
      >
        <DropdownMenuLabel>{t('answerActions.title')}</DropdownMenuLabel>
        <DropdownMenuItem
          icon={<FilePlus2 aria-hidden />}
          disabled={!target.projectId}
          onSelect={() => run({ action: 'save_page', project_id: target.projectId })}
        >
          {t('answerActions.savePage')}
        </DropdownMenuItem>
        <DropdownMenuSub>
          <DropdownMenuSubTrigger icon={<SquareCheckBig aria-hidden />}>
            {t('answerActions.createTask')}
          </DropdownMenuSubTrigger>
          <DropdownMenuSubContent className="max-h-72 overflow-y-auto">
            <DropdownMenuLabel>{t('answerActions.pickDatabase')}</DropdownMenuLabel>
            {databases.isPending ? (
              <DropdownMenuItem disabled>{t('answerActions.loading')}</DropdownMenuItem>
            ) : databases.data?.length ? (
              databases.data.map((database) => (
                <DropdownMenuItem
                  key={database.id}
                  onSelect={() => run({ action: 'create_task', database_id: database.id })}
                >
                  {database.title || t('sources.untitled')}
                </DropdownMenuItem>
              ))
            ) : (
              <DropdownMenuItem disabled>{t('answerActions.noDatabase')}</DropdownMenuItem>
            )}
          </DropdownMenuSubContent>
        </DropdownMenuSub>
        <DropdownMenuItem
          icon={<Lightbulb aria-hidden />}
          disabled={!evidence && !target.projectId}
          onSelect={() =>
            run(
              evidence
                ? { action: 'add_fact' }
                : { action: 'add_fact', project_id: target.projectId },
            )
          }
        >
          {t('answerActions.addFact')}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
