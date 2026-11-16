import { ChevronDown, Clock, PanelRightClose, Shield, SquarePen, GitFork } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { Chip } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import {
  AssistantMessage,
  CitationRef,
  Composer,
  SourceItem,
  SourceList,
  UserMessage,
} from '@/components/ui/Chat'
import { iconSm, iconXs } from '@/components/ui/icon'
import { Mark } from '@/components/ui/Mark'
import { useShell } from '@/features/shell/ShellContext'
import { conversation, formatDate } from './fixture'

export function AskPanel() {
  const { t, i18n } = useTranslation()
  const { setPanelOpen } = useShell()
  const { scope } = conversation
  return (
    <>
      <div className="flex h-(--topbar-height) shrink-0 items-center gap-2 border-b border-border pr-2 pl-4">
        <h2 className="mr-auto flex items-center gap-2 font-display text-lg font-semibold tracking-heading">
          <Mark size={18} />
          {t('ask.title')}
        </h2>
        <IconButton label={t('ask.newChat')} icon={<SquarePen aria-hidden />} />
        <IconButton label={t('ask.history')} icon={<Clock aria-hidden />} />
        <IconButton
          label={t('shell.hidePanel', { name: t('ask.title') })}
          icon={<PanelRightClose aria-hidden />}
          onClick={() => setPanelOpen(false)}
        />
      </div>

      <div className="flex shrink-0 items-center gap-2 px-4 pt-3 text-xs text-fg-subtle">
        {t('ask.scope')}
        <Chip className="pl-0.75" aria-label={t('ask.changeScope', { name: scope.name })}>
          <Avatar name={scope.name} identity={scope.identity} size="xs" shape="square" decorative />
          {scope.name}
          <ChevronDown aria-hidden className={`${iconSm} -ml-0.5 text-fg-subtle`} />
        </Chip>
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto px-4 pt-5 pb-4">
        <UserMessage>{conversation.question}</UserMessage>
        <AssistantMessage
          author="Syna"
          trail={
            <>
              <GitFork aria-hidden className={iconXs} />
              {t('ask.trail', {
                memories: conversation.memoriesRead,
                sources: conversation.sourcesRead,
              })}
            </>
          }
          sources={
            <SourceList count={conversation.sources.length}>
              {conversation.sources.map((memory, index) => (
                <SourceItem
                  key={memory.citeKey}
                  href={memory.url}
                  index={index + 1}
                  source={memory.source}
                  citeKey={memory.citeKey}
                  title={memory.title}
                  date={formatDate(memory.date, i18n.language, false)}
                  level={memory.level}
                />
              ))}
            </SourceList>
          }
        >
          <p>
            The deadline moved from November 14 to November 28 because Okta users were stuck in a
            redirect loop during the enterprise{' '}
            <span className="whitespace-nowrap">
              pilot <CitationRef index={1} href={conversation.sources[0]?.url} />.
            </span>{' '}
            Instead of patching the old flow, the team chose to ship the new OIDC provider alongside
            local login, which added two weeks of session{' '}
            <span className="whitespace-nowrap">
              work <CitationRef index={2} href={conversation.sources[1]?.url} />.
            </span>
          </p>
        </AssistantMessage>
      </div>

      <div className="shrink-0 px-3 pb-3">
        <Composer placeholder={t('ask.placeholder', { scope: scope.name })} onSubmit={() => {}} />
        <p className="mt-2 flex items-center gap-1.5 px-1 text-xs text-fg-subtle">
          <Shield aria-hidden className={iconXs} />
          {t('ask.note')}
        </p>
      </div>
    </>
  )
}
