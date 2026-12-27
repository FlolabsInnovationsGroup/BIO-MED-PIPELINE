import AtlasPhone
import SwiftUI

/// The smallest screen that can pair a phone, read Apple Health and record a Polar H10.
@main
struct AtlasPhoneApp: App {
    @StateObject private var model = PhoneModel()
    var body: some Scene { WindowGroup { PhoneView(model: model) } }
}

@MainActor
final class PhoneModel: ObservableObject {
    @Published var note = ""
    let uploader: Uploader?
    let health: HealthBridge?
    let strap: PolarH10Stream?

    init() {
        // AtlasBaseURL is set in Info.plist, so that no address is written in the public repository.
        let text = Bundle.main.object(forInfoDictionaryKey: "AtlasBaseURL") as? String ?? ""
        uploader = URL(string: text).flatMap { try? Uploader(base: $0) }
        health = uploader.map { HealthBridge(uploader: $0, history: Calendar.current.date(byAdding: .day, value: -30, to: Date()) ?? Date()) }
        strap = uploader.map { PolarH10Stream(uploader: $0) }
        if UserDefaults.standard.bool(forKey: "health-on") { health?.start() }
        if uploader == nil { note = "The server address is missing in this build." }
    }

    func run(_ done: String, _ work: @escaping () async throws -> Void) {
        Task {
            do { try await work(); note = done } catch UploadError.pairing(let why) { note = why } catch { note = "That did not work: \(error.localizedDescription)" }
        }
    }
}

struct PhoneView: View {
    @ObservedObject var model: PhoneModel
    @State private var code = ""
    @State private var strapId = ""

    var body: some View {
        Form {
            Section("Pair this phone") {
                TextField("Code from your page", text: $code).textInputAutocapitalization(.characters).autocorrectionDisabled()
                Button("Pair") { model.run("Paired.") { try await model.uploader?.pair(code: code, label: "iPhone") } }
                Button("Unpair and delete what waits here", role: .destructive) {
                    model.run("Unpaired.") { try await model.uploader?.unpair(); model.health?.forgetAnchors() }
                }
            }
            Section {
                Button("Connect Apple Health") {
                    model.run("Read. If something is missing, check Health > Sharing > Apps.") {
                        try await model.health?.askPermission()
                        UserDefaults.standard.set(true, forKey: "health-on")
                        model.health?.start()
                        try await model.health?.syncAll()
                    }
                }
            } header: { Text("Apple Health") } footer: { Text("Apple does not tell this app when you refuse a kind of data. It then looks as if there were none.") }
            if let strap = model.strap { StrapSection(strap: strap, id: $strapId, model: model) }
            if !model.note.isEmpty { Section { Text(model.note) } }
        }
    }
}

struct StrapSection: View {
    @ObservedObject var strap: PolarH10Stream
    @Binding var id: String
    let model: PhoneModel

    var body: some View {
        Section("Polar H10") {
            TextField("Code on the strap", text: $id).autocorrectionDisabled()
            Text(strap.state)
            if let hr = strap.heartRate { Text("\(hr) bpm") }
            Button("Start recording") { model.run("") { try strap.begin(deviceId: id) } }.disabled(id.isEmpty)
            Button("Stop and save") { model.run("Saved.") { await strap.end() } }
        }
    }
}
