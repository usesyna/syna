import { useViewer } from '../lines/context'
import { Advanced, Section } from '../lines/Line'
import { pageEditable } from '../lines/registry'
import { SettingsPage } from '../lines/SettingsPage'
import { CostLine } from './ai/CostLine'
import { DirectMessagesLine, LimitLine } from './ai/LimitLine'
import { ModelLine } from './ai/ModelLine'
import { SearchIndexLine } from './ai/SearchIndexLine'
import { WhoKnowsLine } from './ai/WhoKnowsLine'

export default function AiPage() {
  const manages = pageEditable('ws.models', useViewer())
  return (
    <SettingsPage page="ws.models" start={manages ? 'ws.cost' : undefined}>
      <Section>
        <LimitLine />
        <DirectMessagesLine />
        <WhoKnowsLine />
        <CostLine />
      </Section>
      <Advanced>
        <ModelLine id="ws.modelAnswers" />
        <ModelLine id="ws.modelJobs" />
        <ModelLine id="ws.modelSearch" />
        <SearchIndexLine />
      </Advanced>
    </SettingsPage>
  )
}
