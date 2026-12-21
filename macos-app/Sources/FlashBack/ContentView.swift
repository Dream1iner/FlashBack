import AppKit
import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var store: DiskStore
    @EnvironmentObject private var themes: ThemeSwitcher
    @State private var selection: Disk.ID?

    var body: some View {
        NavigationSplitView {
            List(selection: $selection) {
                Section("Devices") {
                    ForEach(store.disks) { disk in
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(disk.title).fontWeight(.semibold)
                                Text(disk.subtitle).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button {
                                store.eject(disk)
                            } label: {
                                Image(systemName: "eject.fill")
                            }
                            .buttonStyle(.borderless)
                            // never while a job writes: the disk would go from under it
                            .disabled(store.running || store.ejecting.contains(disk.id))
                            .help("Eject \(disk.title)")
                            .accessibilityLabel("Eject \(disk.title)")
                        }
                        .padding(.vertical, 2)
                        .tag(disk.id)
                    }
                }
            }
            // the selection is the job's disk while it runs
            .disabled(store.running)
            .overlay {
                if store.disks.isEmpty {
                    VStack(spacing: 6) {
                        Text(store.scanning ? "Looking for cards…" : "No card or iPod found")
                        if let e = store.error {
                            Text(e).font(.caption).foregroundStyle(.secondary)
                        } else if !store.scanning {
                            Text("Insert a card reader or connect an iPod, then refresh.")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .multilineTextAlignment(.center)
                    .padding()
                }
            }
            // Opaque, not the translucent sidebar: the theme page-turn works
            // from a snapshot of the window, and translucency can't be
            // snapshotted (Theme.swift).
            .scrollContentBackground(.hidden)
            .background(Color(nsColor: .windowBackgroundColor).ignoresSafeArea())
            .navigationSplitViewColumnWidth(min: 220, ideal: 250)
        } detail: {
            VStack(spacing: 0) {
                if let disk = store.disks.first(where: { $0.id == selection }) {
                    SetupView(disk: disk).id(disk.id)
                } else {
                    Text("Choose a card on the left")
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                ActivityPanel()
            }
        }
        .toolbar {
            ToolbarItemGroup {
                ThemeButton(switcher: themes)
                // a clear gap, so a click meant for one never lands on the other
                Color.clear.frame(width: 28, height: 1).accessibilityHidden(true)
                Button {
                    store.refresh()
                } label: {
                    Label("Refresh", systemImage: "arrow.clockwise")
                }
                .disabled(store.running)
                .help("Look for cards and iPods again")
            }
        }
        .toolbarBackground(Color(nsColor: .windowBackgroundColor), for: .windowToolbar)
        .toolbarBackground(.visible, for: .windowToolbar)
        .alert("Could not eject", isPresented: Binding(
            get: { store.ejectError != nil },
            set: { if !$0 { store.ejectError = nil } }
        )) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(store.ejectError ?? "")
        }
        .onChange(of: store.disks) { disks in
            guard !store.running else { return }   // the job's disk stays selected
            if selection == nil || !disks.contains(where: { $0.id == selection }) {
                selection = disks.first?.id
            }
        }
        // a CARD READER confirmation holds for the disk it was typed for only
        .onChange(of: selection) { _ in store.clearReaderConfirmation() }
        .sheet(item: $store.modelRequest) { request in
            ModelQuestion(request: request)
        }
    }
}

/// Asked when the engine stopped a sync before copying anything: the
/// library is past what a 1st-3rd generation iPod shows, and nothing on the
/// iPod says which generation it is. Nothing is filled in for the user.
struct ModelQuestion: View {
    let request: DiskStore.ModelRequest
    @EnvironmentObject private var store: DiskStore
    @Environment(\.dismiss) private var dismiss
    private let catalog = Engine.loadCatalog()
    @State private var model = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Which iPod is this?").font(.headline)
            Text("The library is larger than the 1st, 2nd and 3rd generation iPods can show (they show an empty library past it). Later iPods don't have this limit. This iPod doesn't say which generation it is, so choose it. Nothing has been copied yet.")
                .fixedSize(horizontal: false, vertical: true)
            Picker("iPod", selection: $model) {
                Text("Choose…").tag("")
                ForEach(catalog?.models ?? []) { Text($0.name).tag($0.id) }
            }
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) {
                    store.append("Sync cancelled: nothing was written.")
                    dismiss()
                }
                .keyboardShortcut(.cancelAction)
                Button("Continue Sync") {
                    let job = request.rerun(model)
                    dismiss()
                    store.start(job)
                }
                .disabled(model.isEmpty)
            }
        }
        .padding(20)
        .frame(width: 440)
    }
}

/// The strong confirmation for a disk the engine can't vouch for: not an
/// iPod, not known as a card reader, and nothing tells a card reader from
/// a USB stick or a drive. The user types CARD READER diskN; Cancel is the
/// default button.
struct ReaderConfirmation: View {
    let disk: Disk
    let onConfirm: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var typed = ""

    private var phrase: String { "CARD READER \(disk.id)" }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Is \(disk.id) a card reader?").font(.headline)
            LabeledContent("Disk", value: disk.id)
            LabeledContent("Name", value: disk.mediaName.isEmpty ? "—" : disk.mediaName)
            LabeledContent("Size", value: disk.sizeText)
            Text("FlashBack can't tell what kind of device this is. Continue only if it is a card reader with a card in it, not a USB stick and not a drive: everything on it will be erased or changed.")
                .fixedSize(horizontal: false, vertical: true)
            Text("To continue, type \(phrase)").font(.callout)
            TextField(phrase, text: $typed)
                .textFieldStyle(.roundedBorder)
                .font(.system(.body, design: .monospaced))
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                    .keyboardShortcut(.defaultAction)
                Button("Continue") {
                    onConfirm()
                    dismiss()
                }
                .disabled(typed.trimmingCharacters(in: .whitespaces) != phrase)
            }
        }
        .padding(20)
        .frame(width: 460)
    }
}

struct SetupView: View {
    let disk: Disk
    @EnvironmentObject private var store: DiskStore

    private let catalog = Engine.loadCatalog()
    @State private var model = ""          // "" = not chosen yet
    @State private var detection: ModelDetector.Detection?
    @State private var firmwareFile = ""
    @State private var askingReader = false

    /// Writes need the CARD READER confirmation on a disk the engine says
    /// "confirm" for (store.writable).
    private var writable: Bool { store.writable(disk) }
    private var confirmedReader: Bool { disk.needsReaderConfirmation && writable }

    private var syncMount: String? {
        if case .ready(let mp) = disk.musicState { return mp }
        return nil
    }

    private var canSync: Bool {
        // through a mount the volume is the user's; raw goes to the device
        syncMount != nil || (disk.musicState == .rawOnly && writable)
    }

    private var musicStatus: String {
        switch disk.musicState {
        case .ready(let mp): return "Ready to sync · \(mp)"
        case .notStartedInIPod: return "Not started in the iPod yet"
        case .notMounted: return "No music partition mounted"
        case .rawOnly: return "Ready to sync · directly (macOS can't mount this iPod safely)"
        }
    }

    private var detectionNote: String {
        guard let d = detection else {
            return "Couldn't tell the iPod model from this disk (a card in a reader never shows it). Choose it yourself."
        }
        if d.model == model { return "Detected from \(d.source)." }
        return "Detected from \(d.source) as \(catalog?.models.first(where: { $0.id == d.model })?.name ?? d.model); you chose another."
    }

    private var firmwares: [Catalog.Firmware] { catalog?.firmwares(for: model) ?? [] }

    var body: some View {
        Form {
            if disk.needsReaderConfirmation {
                Section("Card Reader") {
                    HStack(alignment: .firstTextBaseline) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(writable ? "Confirmed as a card reader" : "Not known to be a card reader").fontWeight(.medium)
                            Text("This disk isn't an iPod, and nothing macOS reports tells a card reader from a USB stick or a drive. Erasing, fixing or a direct sync needs your typed confirmation first.")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer()
                        Button("Confirm Card Reader…") { askingReader = true }
                            .disabled(store.running || writable)
                    }
                }
            }
            Section {
                LabeledContent("Card", value: disk.subtitle)
                LabeledContent("Writing", value: "Small chunks, end of card checked, firmware verified")
                if let catalog {
                    Picker("iPod", selection: $model) {
                        if model.isEmpty { Text("Choose…").tag("") }
                        ForEach(catalog.models) { Text($0.name).tag($0.id) }
                    }
                    Text(detectionNote)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Picker("Firmware", selection: $firmwareFile) {
                        ForEach(firmwares) { Text($0.label).tag($0.file) }
                    }
                } else {
                    Text("Firmware catalog missing from the app. Rebuild with build_app.sh.")
                        .foregroundStyle(.red)
                }
                HStack {
                    Spacer()
                    Button("Erase and Set Up…", action: confirmAndFlash)
                        .tint(.red)
                        .buttonStyle(.borderedProminent)
                        .disabled(store.running || !writable || catalog == nil || model.isEmpty || firmwareFile.isEmpty || Engine.executable == nil)
                }
            } header: {
                Text("Set Up Card").font(.title2).bold()
            }

            if disk.guarded {
                Section("Disk End") {
                    HStack(alignment: .firstTextBaseline) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("The music partition reaches the last sector of this iPod").fontWeight(.medium)
                            Text("macOS can't read that sector, so it drops the iPod a few seconds after connecting. Fixing shortens the partition by 1 MiB. Music stays, the format stays FAT32. Afterwards, disconnect the iPod and connect it again.")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer()
                        Button("Fix Disk End…", action: confirmAndFixEnd)
                            .disabled(store.running || !writable || Engine.executable == nil)
                    }
                }
            }

            Section("Music") {
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(musicStatus).fontWeight(.medium)
                        Text("Sync works only on a flashed card that the iPod has started from once. Flash, put the card in the iPod, start it, then connect the iPod or put the card back in the reader.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer()
                    Button("Sync Music…", action: chooseAndSync)
                        .buttonStyle(.borderedProminent)
                        .disabled(store.running || !canSync || Engine.executable == nil)
                }
            }

        }
        .formStyle(.grouped)
        .navigationTitle(disk.title)
        .onAppear {
            detection = ModelDetector.detect(disk)
            if let d = detection, catalog?.models.contains(where: { $0.id == d.model }) == true {
                model = d.model
            }
            pickDefaultFirmware()
        }
        .onChange(of: model) { _ in pickDefaultFirmware() }
        .sheet(isPresented: $askingReader) {
            ReaderConfirmation(disk: disk) { store.confirmReader(disk) }
        }
    }

    private func pickDefaultFirmware() {
        firmwareFile = catalog?.defaultFirmware(for: model)?.file ?? ""
    }

    private func confirmAndFlash() {
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = "Erase \(disk.title)?"
        alert.informativeText = "Everything on \(disk.id) (\(disk.sizeText)) will be erased, then the iPod firmware and an empty music partition are written."
        alert.addButton(withTitle: "Erase")
        alert.addButton(withTitle: "Cancel")
        alert.buttons.first?.hasDestructiveAction = true
        guard alert.runModal() == .alertFirstButtonReturn else { return }

        let d = disk, m = model, fw = firmwareFile, ok = confirmedReader
        store.start { say in try FlashJob.run(disk: d, model: m, firmwareFile: fw, confirmed: ok, onLine: say) }
    }

    private func confirmAndFixEnd() {
        let alert = NSAlert()
        alert.messageText = "Fix the end of \(disk.title)?"
        alert.informativeText = "The music partition on \(disk.id) will be shortened by 1 MiB so it stops before the sector the iPod can't read. Music and the FAT32 format are kept. If music sits in that last 1 MiB, nothing is changed."
        alert.addButton(withTitle: "Fix")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let d = disk, ok = confirmedReader
        store.start { say in try FixEndJob.run(disk: d, confirmed: ok, onLine: say) }
    }

    private func chooseAndSync() {
        guard canSync else { return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = true
        panel.prompt = "Sync"
        panel.message = "Choose music folders or files to add to the iPod"
        guard panel.runModal() == .OK, !panel.urls.isEmpty else { return }
        let paths = panel.urls.map(\.path)
        let d = disk
        if let mp = syncMount {
            store.start { say in try SyncJob.run(disk: d, mountPoint: mp, paths: paths, onLine: say) }
        } else {
            let ok = confirmedReader
            store.start { say in try SyncJob.runRaw(disk: d, paths: paths, confirmed: ok, onLine: say) }
        }
    }
}

/// A small light with a one-word status. Fixed size, so the window never
/// changes height when the state changes.
struct StatusLamp: View {
    enum Phase { case idle, working, done, failed }
    let state: Phase

    private var color: Color {
        switch state {
        case .idle: return .gray
        case .working: return .yellow
        case .done: return .green
        case .failed: return .red
        }
    }

    private var label: String {
        switch state {
        case .idle: return "Ready"
        case .working: return "Working"
        case .done: return "Done"
        case .failed: return "Failed"
        }
    }

    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(color)
                .frame(width: 10, height: 10)
                .shadow(color: color.opacity(state == .idle ? 0 : 0.8), radius: 4)
            Text(label).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Status: \(label)")
    }
}

/// The log and the status lamp, below whatever is selected. Fixed height,
/// and it outlives the selection: a flash ends by ejecting the card, and
/// "Done" must still be there when the card has left the list.
struct ActivityPanel: View {
    @EnvironmentObject private var store: DiskStore

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider()
            HStack {
                StatusLamp(state: store.phase)
                Spacer()
                Button("Show Log File") { ActivityLog.reveal() }
                    .buttonStyle(.link)
                    .font(.caption)
                    .help(ActivityLog.file.path)
            }
            .padding(.horizontal, 16)
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 2) {
                        if store.log.isEmpty {
                            Text("Nothing yet").font(.caption).foregroundStyle(.secondary)
                        }
                        ForEach(Array(store.log.enumerated()), id: \.offset) { item in
                            Text(item.element)
                                .font(.system(.caption, design: .monospaced))
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .id(item.offset)
                        }
                    }
                    .padding(.horizontal, 16)
                }
                .frame(height: 160)
                .onChange(of: store.log.count) { n in proxy.scrollTo(n - 1, anchor: .bottom) }
            }
            .padding(.bottom, 10)
        }
        .background(Color(nsColor: .windowBackgroundColor))
    }
}
