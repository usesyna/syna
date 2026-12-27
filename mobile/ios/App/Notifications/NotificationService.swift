import UserNotifications

/// Opens a notification on the phone before it is shown: neither the relay nor Apple can.
final class NotificationService: UNNotificationServiceExtension {
    override func didReceive(
        _ request: UNNotificationRequest, withContentHandler show: @escaping (UNNotificationContent) -> Void
    ) {
        show(PushMessage.shown(for: request.content))
    }
}
