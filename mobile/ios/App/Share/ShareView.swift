import SwiftUI

struct ShareView: View {
    @ObservedObject var share: Share

    private var place: Waiting.Place? { share.places.first { $0.id == share.place } }

    var body: some View {
        NavigationStack {
            Group {
                if share.places.isEmpty {
                    said("noServer")
                } else if share.state == .nothing {
                    said("nothing")
                } else if share.state == .reading || share.state == .closing {
                    ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    form
                }
            }
            .navigationTitle("title")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("cancel") { share.cancel() }.disabled(!share.canCancel) }
                if !share.places.isEmpty, share.state != .nothing {
                    ToolbarItem(placement: .confirmationAction) { save }
                }
            }
        }
        .tint(Color("Accent"))
    }

    @ViewBuilder private var save: some View {
        if share.state == .saved {
            Label("saved", systemImage: "checkmark").labelStyle(.titleAndIcon).foregroundStyle(.secondary)
        } else if share.state == .saving {
            ProgressView()
        } else {
            Button("save") { Task { await share.save() } }.fontWeight(.semibold).disabled(share.state != .ready)
        }
    }

    private var form: some View {
        Form {
            if let problem = share.problem {
                Section { Text(problem).foregroundStyle(.red) }
            }
            if let missing = share.missing {
                Section { Label(missing, systemImage: "exclamationmark.triangle").foregroundStyle(.red) }
            }
            Section {
                preview
                TextField("note", text: $share.note, axis: .vertical).lineLimit(3...8)
            }
            Section {
                if share.places.count > 1 {
                    Picker("server", selection: $share.place) {
                        ForEach(share.places) { place in
                            VStack(alignment: .leading) {
                                Text(place.host)
                                Text(place.person).font(.footnote).foregroundStyle(.secondary)
                            }
                            .tag(Optional(place.id))
                        }
                    }
                    .pickerStyle(.inline)
                    .labelsHidden()
                } else if let place {
                    LabeledContent("server") {
                        VStack(alignment: .trailing) {
                            Text(place.host)
                            Text(place.person).font(.footnote)
                        }
                    }
                }
            } footer: {
                if share.places.count > 1, let place {
                    Text(String(format: NSLocalizedString("laterThere", comment: ""), place.host))
                } else {
                    Text("later")
                }
            }
        }
        .disabled(share.state != .ready)
    }

    @ViewBuilder private var preview: some View {
        if let picture = share.picture {
            Image(uiImage: picture)
                .resizable()
                .scaledToFit()
                .frame(maxWidth: .infinity, maxHeight: 180)
                .clipShape(.rect(cornerRadius: 8))
                .accessibilityLabel(share.name)
        }
        if share.picture == nil || share.files.count > 1 {
            Label {
                VStack(alignment: .leading, spacing: 2) {
                    Text(share.name).lineLimit(3)
                    if let host = share.url?.host(), share.name != share.url?.absoluteString {
                        Text(host).font(.footnote).foregroundStyle(.secondary)
                    }
                }
            } icon: {
                Image(systemName: share.url != nil ? "link" : share.files.isEmpty ? "text.alignleft" : "doc")
            }
        }
    }

    private func said(_ key: LocalizedStringKey) -> some View {
        Text(key)
            .foregroundStyle(.secondary)
            .multilineTextAlignment(.center)
            .padding(32)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
