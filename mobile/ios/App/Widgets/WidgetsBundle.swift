import SwiftUI
import WidgetKit

@main
struct SynaWidgets: WidgetBundle {
    var body: some Widget {
        TodayWidget()
        CaptureWidget()
    }
}

extension View {
    /// The paper of Syna. Where the system tints the widgets it takes this away by itself.
    func paper() -> some View { containerBackground(Color("Page"), for: .widget) }
}
