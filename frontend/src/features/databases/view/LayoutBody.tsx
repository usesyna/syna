import type { Layout } from '../model/types'
import { BoardView } from '../board/BoardView'
import { ChartView } from '../chart/ChartView'
import { CalendarView } from '../calendar/CalendarView'
import { GalleryView } from '../gallery/GalleryView'
import { ListView } from '../list/ListView'
import { TableView } from '../table/TableView'
import { TimelineView } from '../timeline/TimelineView'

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
  switch (layout) {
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
