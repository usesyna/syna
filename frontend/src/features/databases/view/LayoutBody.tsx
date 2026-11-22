import { Suspense } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { ListLoading } from '@/components/ListLoading'
import type { Layout } from '../model/types'
import { TableView } from '../table/TableView'

const FormView = lazyWithRecovery(() =>
  import('../forms/FormView').then(({ FormView }) => ({ default: FormView })),
)
const BoardView = lazyWithRecovery(() =>
  import('../board/BoardView').then(({ BoardView }) => ({ default: BoardView })),
)
const ChartView = lazyWithRecovery(() =>
  import('../chart/ChartView').then(({ ChartView }) => ({ default: ChartView })),
)
const CalendarView = lazyWithRecovery(() =>
  import('../calendar/CalendarView').then(({ CalendarView }) => ({ default: CalendarView })),
)
const GalleryView = lazyWithRecovery(() =>
  import('../gallery/GalleryView').then(({ GalleryView }) => ({ default: GalleryView })),
)
const ListView = lazyWithRecovery(() =>
  import('../list/ListView').then(({ ListView }) => ({ default: ListView })),
)
const TimelineView = lazyWithRecovery(() =>
  import('../timeline/TimelineView').then(({ TimelineView }) => ({ default: TimelineView })),
)

/** The rows of the open view, in its layout. */
export function LayoutBody({
  layout,
  scroller,
  chartSettings,
}: {
  layout: Layout
  scroller: HTMLElement | null
  chartSettings?: { open: boolean; onClose: () => void; embedded?: boolean }
}) {
  return (
    <Suspense fallback={<ListLoading className="px-6" />}>
      <View layout={layout} scroller={scroller} chartSettings={chartSettings} />
    </Suspense>
  )
}

function View({ layout, scroller, chartSettings }: Parameters<typeof LayoutBody>[0]) {
  switch (layout) {
    case 'form':
      return <FormView />
    case 'board':
      return <BoardView />
    case 'list':
      return <ListView />
    case 'gallery':
      return <GalleryView />
    case 'calendar':
      return <CalendarView />
    case 'chart':
      return <ChartView {...chartSettings} />
    case 'timeline':
      return <TimelineView />
    default:
      return <TableView scroller={scroller} />
  }
}
