import Foundation
import UniformTypeIdentifiers

extension URL {
    /// The type of a file by its name, as the server is told it.
    var mimeType: String {
        UTType(filenameExtension: pathExtension)?.preferredMIMEType ?? "application/octet-stream"
    }
}
