import type { Layout } from '../model/types'
import { BoardView } from '../board/BoardView'
import { CalendarView } from '../calendar/CalendarView'
import { GalleryView } from '../gallery/GalleryView'
import { ListView } from '../list/ListView'
import { TableView } from '../table/TableView'
import { TimelineView } from '../timeline/TimelineView'

/** The rows of the open view, in its layout. */
export function LayoutBody({ layout, scroller }: { layout: Layout; scroller: HTMLElement | null }) {
  switch (layout) {
    case 'board':
      return <BoardView />
    case 'list':
      return <ListView scroller={scroller} />
    case 'gallery':
      return <GalleryView />
    case 'calendar':
      return <CalendarView />
    case 'timeline':
      return <TimelineView />
    default:
      return <TableView scroller={scroller} />
  }
}
