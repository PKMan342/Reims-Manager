import AppKit
import Network
import SwiftUI
import Darwin
import UniformTypeIdentifiers

private let linkHost = NWEndpoint.Host("10.0.4.100")
private let linkPort = NWEndpoint.Port(rawValue: 45871)!

struct GuestUSBDevice: Decodable, Identifiable {
    let id: String
    let description: String
    let device_type: String?
    let connection_hint: String?
    let attached: Bool
    let available_on_host: Bool
    let already_represented: Bool?
}

struct GuestLinkReply: Decodable {
    let ok: Bool
    let protocol_version: Int?
    let host_version: String?
    let vm: String?
    let state: String?
    let share_url: String?
    let share_available: Bool?
    let share_message: String?
    let locations: [ShareLocation]?
    let entries: [ShareEntry]?
    let data: String?
    let size: Int?
    let done: Bool?
    let upload_id: String?
    let temp_path: String?
    let devices: [GuestUSBDevice]?
    let usb_error: String?
    let capacity: Capacity?
    let message: String?
    let error: String?

    struct Capacity: Decodable {
        let used: Int
        let limit: Int
    }
}

struct ShareLocation: Decodable, Identifiable {
    let id: String
    let name: String
}

struct ShareEntry: Decodable, Identifiable {
    let name: String
    let path: String
    let is_directory: Bool
    let size: Int
    var id: String { path }
}

private final class LinkRequest: @unchecked Sendable {
    private let lock = NSLock()
    private var completed = false
    private let connection: NWConnection
    private let requestData: Data
    private let continuation: CheckedContinuation<Data, Error>
    private var received = Data()

    init(connection: NWConnection, requestData: Data, continuation: CheckedContinuation<Data, Error>) {
        self.connection = connection
        self.requestData = requestData
        self.continuation = continuation
    }

    func start() {
        connection.stateUpdateHandler = { [self] state in
            switch state {
            case .ready:
                self.connection.send(content: self.requestData, completion: .contentProcessed { error in
                    if let error { self.finish(.failure(error)); return }
                    self.receiveNext()
                })
            case .failed(let error):
                self.finish(.failure(error))
            case .cancelled:
                self.finish(.failure(LinkError.disconnected))
            default:
                break
            }
        }
        connection.start(queue: .global(qos: .userInitiated))
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 30) { [weak self] in
            self?.finish(.failure(LinkError.disconnected))
        }
    }

    private func receiveNext() {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 8192) { [self] data, _, complete, error in
            if let error { self.finish(.failure(error)); return }
            if let data { self.received.append(data) }
            if self.received.count > 8 * 1024 * 1024 {
                self.finish(.failure(LinkError.responseTooLarge)); return
            }
            if let newline = self.received.firstIndex(of: 10) {
                self.finish(.success(self.received[..<newline]))
            } else if complete {
                self.finish(.failure(LinkError.disconnected))
            } else {
                self.receiveNext()
            }
        }
    }

    private func finish(_ result: Result<Data, Error>) {
        lock.lock()
        guard !completed else { lock.unlock(); return }
        completed = true
        lock.unlock()
        connection.stateUpdateHandler = nil
        connection.cancel()
        continuation.resume(with: result)
    }
}

private enum LinkError: LocalizedError {
    case disconnected
    case responseTooLarge
    case host(String)

    var errorDescription: String? {
        switch self {
        case .disconnected:
            return "Reims Manager disconnected. Keep it open on Linux and try again."
        case .responseTooLarge:
            return "The Linux host sent an unexpectedly large response."
        case .host(let message):
            return message
        }
    }
}

private enum ReimsLinkClient {
    // Bind to the private Link adapter even when another interface owns the default route.
    private static func linkParameters() -> NWParameters {
        let parameters = NWParameters.tcp
        var interfaces: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&interfaces) == 0, let first = interfaces else { return parameters }
        defer { freeifaddrs(interfaces) }
        var cursor: UnsafeMutablePointer<ifaddrs>? = first
        while let current = cursor {
            let entry = current.pointee
            if let address = entry.ifa_addr, address.pointee.sa_family == UInt8(AF_INET) {
                let ipv4 = UnsafeRawPointer(address).assumingMemoryBound(to: sockaddr_in.self).pointee.sin_addr
                let host = UInt32(bigEndian: ipv4.s_addr)
                if host & 0xffffff00 == 0x0a000400 {
                    let local = String(cString: inet_ntoa(ipv4))
                    parameters.requiredLocalEndpoint = .hostPort(host: NWEndpoint.Host(local), port: .any)
                    break
                }
            }
            cursor = entry.ifa_next
        }
        return parameters
    }

    static func addresses() -> [String] {
        var interfaces: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&interfaces) == 0, let first = interfaces else { return [] }
        defer { freeifaddrs(interfaces) }
        var result: [String] = []
        var cursor: UnsafeMutablePointer<ifaddrs>? = first
        while let current = cursor {
            let entry = current.pointee
            if let address = entry.ifa_addr, address.pointee.sa_family == UInt8(AF_INET) {
                let ipv4 = UnsafeRawPointer(address).assumingMemoryBound(to: sockaddr_in.self).pointee.sin_addr
                let value = String(cString: inet_ntoa(ipv4))
                if !value.hasPrefix("127.") && !result.contains(value) { result.append(value) }
            }
            cursor = entry.ifa_next
        }
        return result
    }

    static func request(_ action: String, id: String? = nil, fields: [String: Any] = [:]) async throws -> GuestLinkReply {
        var object: [String: Any] = ["action": action]
        if let id { object["id"] = id }
        fields.forEach { object[$0.key] = $0.value }
        let data = try JSONSerialization.data(withJSONObject: object) + Data([10])
        let connection = NWConnection(host: linkHost, port: linkPort, using: linkParameters())
        let response = try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Data, Error>) in
            LinkRequest(connection: connection, requestData: data, continuation: continuation).start()
        }
        let decoded = try JSONDecoder().decode(GuestLinkReply.self, from: response)
        if !decoded.ok { throw LinkError.host(decoded.error ?? "Linux could not complete that action.") }
        return decoded
    }
}

@MainActor
private final class ReimsLinkModel: ObservableObject {
    @Published var vmName = "Waiting for Linux…"
    @Published var devices: [GuestUSBDevice] = []
    @Published var capacity = GuestLinkReply.Capacity(used: 0, limit: 4)
    @Published var shareURL: String?
    @Published var shareAvailable = false
    @Published var shareMessage = "Choose a Linux folder in Reims Manager first."
    @Published var shareEntries: [ShareEntry] = []
    @Published var sharePath = ""
    @Published var locations: [ShareLocation] = []
    @Published var location = "main"
    @Published var paused = false
    @Published var transferring = false
    @Published var clipboardSync = false
    private var lastClipboardChange = NSPasteboard.general.changeCount
    @Published var transferStatus: String?
    @Published var transferHistory: [String] = []
    @Published var queueCount = 0
    private var transferQueue: [(URL, String, String)] = []
    private var processingQueue = false
    @Published var isConnected = false
    @Published var usbError: String?
    @Published var connectionDetail = ""
    @Published var hostVersion = "Unknown"
    @Published var protocolVersion = 0
    @Published var busyDevice: String?
    @Published var errorMessage: String?
    @Published var infoMessage: String?

    func refresh() async {
        do {
            let reply = try await ReimsLinkClient.request("status", fields: ["addresses": ReimsLinkClient.addresses()])
            hostVersion = reply.host_version ?? "Older host"
            protocolVersion = reply.protocol_version ?? 1
            vmName = reply.vm ?? "macOS VM"
            devices = reply.devices ?? []
            usbError = reply.usb_error
            if let newCapacity = reply.capacity { capacity = newCapacity }
            locations = reply.locations ?? []
            if !locations.contains(where: { $0.id == location }) { location = locations.first?.id ?? "main" }
            shareURL = reply.share_url
            shareAvailable = reply.share_available ?? false
            shareMessage = reply.share_message ?? "Choose a Linux folder in Reims Manager first."
            if shareAvailable && !isConnected { await browseShare(path: sharePath) }
            isConnected = true
            connectionDetail = ""
        } catch {
            let wasConnected = isConnected
            isConnected = false
            connectionDetail = error.localizedDescription
            if wasConnected { errorMessage = error.localizedDescription }
        }
    }

    func toggle(_ device: GuestUSBDevice) async {
        busyDevice = device.id
        defer { busyDevice = nil }
        do {
            let action = device.attached ? "usb.detach" : "usb.attach"
            let reply = try await ReimsLinkClient.request(action, id: device.id)
            if let message = reply.message { infoMessage = message }
            await refresh()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func openSharedFolder() {
        guard let shareURL, let url = URL(string: shareURL) else {
            infoMessage = "In Reims Manager on Linux, set a shared folder for this VM first."
            return
        }
        NSWorkspace.shared.open(url)
    }

    func browseShare(path: String) async {
        guard shareAvailable else { return }
        do {
            let reply = try await ReimsLinkClient.request("file.list", fields: ["path": path, "location": location])
            sharePath = path
            shareEntries = reply.entries ?? []
        } catch { errorMessage = error.localizedDescription }
    }

    func syncClipboard() async {
        guard clipboardSync, isConnected else { return }
        let count = NSPasteboard.general.changeCount
        if count != lastClipboardChange {
            lastClipboardChange = count
            await sendClipboard()
        }
    }

    func benchmark() async {
        let result = await Task.detached(priority: .utility) { () -> String in
            let deadline = ProcessInfo.processInfo.systemUptime + 0.5
            var value: UInt64 = 1
            var iterations = 0
            while ProcessInfo.processInfo.systemUptime < deadline {
                for _ in 0..<1024 { value = value &* 6364136223846793005 &+ 1 }
                iterations += 1024
            }
            return "Guest CPU sample: \(iterations) iterations in 0.5 s (checksum \(value))."
        }.value
        infoMessage = result
    }

    func sendClipboard() async {
        guard let text = NSPasteboard.general.string(forType: .string) else {
            infoMessage = "The clipboard contains no text."
            return
        }
        do {
            let reply = try await ReimsLinkClient.request("clipboard.send", fields: ["text": text])
            infoMessage = reply.message ?? "Clipboard sent to Linux."
        } catch { errorMessage = error.localizedDescription }
    }

    func receiveClipboard() async {
        do {
            let reply = try await ReimsLinkClient.request("clipboard.read")
            if let text = reply.message {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(text, forType: .string)
                infoMessage = "Linux clipboard copied to macOS."
            }
        } catch { errorMessage = error.localizedDescription }
    }

    func uploadFile() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true; panel.canChooseDirectories = false; panel.allowsMultipleSelection = true
        guard panel.runModal() == .OK else { return }
        enqueue(panel.urls)
    }

    func enqueue(_ files: [URL]) {
        guard shareAvailable else { return }
        let folder = sharePath
        for file in files where file.isFileURL {
            let destination = folder.isEmpty ? file.lastPathComponent : "\(folder)/\(file.lastPathComponent)"
            transferQueue.append((file, destination, location))
        }
        queueCount = transferQueue.count
        guard !processingQueue else { return }
        processingQueue = true
        Task {
            while !transferQueue.isEmpty {
                let (file, destination, share) = transferQueue.removeFirst()
                queueCount = transferQueue.count
                await transferUpload(file, destination: destination, share: share)
            }
            processingQueue = false
        }
    }

    private func transferUpload(_ file: URL, destination: String, share: String) async {
        transferring = true
        defer { transferring = false }
        var uploadHandle: (String, String)?
        do {
            let start = try await ReimsLinkClient.request("file.begin_upload", fields: ["path": destination, "location": share])
            guard let id = start.upload_id, let temp = start.temp_path else { throw LinkError.host("Linux did not create the upload handle.") }
            uploadHandle = (id, temp)
            let scoped = file.startAccessingSecurityScopedResource(); defer { if scoped { file.stopAccessingSecurityScopedResource() } }
            let handle = try FileHandle(forReadingFrom: file); defer { try? handle.close() }
            var offset = 0
            while let chunk = try handle.read(upToCount: 4 * 1024 * 1024), !chunk.isEmpty {
                while paused { try await Task.sleep(for: .milliseconds(250)) }
                let fields: [String: Any] = ["upload_id": id, "temp_path": temp, "data": chunk.base64EncodedString(), "location": share, "offset": offset]
                var sent = false
                for attempt in 0..<3 {
                    do {
                        _ = try await ReimsLinkClient.request("file.upload_chunk", fields: fields)
                        sent = true
                        break
                    } catch {
                        if attempt == 2 { throw error }
                        transferStatus = "Reconnecting…"
                        try await Task.sleep(for: .seconds(attempt + 1))
                    }
                }
                guard sent else { throw LinkError.disconnected }
                offset += chunk.count; transferStatus = "Sending… \(offset / 1_048_576) MB"
            }
            let finish = try await ReimsLinkClient.request("file.finish_upload", fields: ["upload_id": id, "temp_path": temp, "path": destination, "location": share])
            uploadHandle = nil
            transferStatus = finish.message ?? "File sent to Linux."
            transferHistory.insert("Sent: " + file.lastPathComponent, at: 0)
            transferHistory = Array(transferHistory.prefix(30))
            await browseShare(path: sharePath)
        } catch {
            if let uploadHandle {
                _ = try? await ReimsLinkClient.request("file.abort_upload", fields: ["upload_id": uploadHandle.0, "temp_path": uploadHandle.1, "location": share])
            }
            errorMessage = error.localizedDescription
        }
    }

    func download(_ entry: ShareEntry) {
        let share = location
        let panel = NSSavePanel(); panel.nameFieldStringValue = entry.name
        guard panel.runModal() == .OK, let target = panel.url else { return }
        Task {
            do {
                guard let output = FileHandle(forWritingAtPath: target.path) ?? createFileHandle(target) else { throw LinkError.host("Could not create the destination file.") }
                defer { try? output.close() }
                try output.truncate(atOffset: 0)
                var offset = 0
                while true {
                    let reply = try await ReimsLinkClient.request("file.read_chunk", fields: ["path": entry.path, "offset": offset, "location": share])
                    guard let encoded = reply.data, let chunk = Data(base64Encoded: encoded) else { throw LinkError.host("Linux returned invalid file data.") }
                    try output.write(contentsOf: chunk); offset += chunk.count
                    transferStatus = "Receiving… \(offset / 1_048_576) MB"
                    if reply.done == true { break }
                }
                transferStatus = "Saved \(entry.name) to macOS."
                transferHistory.insert("Received: " + entry.name, at: 0)
                transferHistory = Array(transferHistory.prefix(30))
            } catch { errorMessage = error.localizedDescription }
        }
    }

    private func createFileHandle(_ url: URL) -> FileHandle? { FileManager.default.createFile(atPath: url.path, contents: nil) ? FileHandle(forWritingAtPath: url.path) : nil }
}

@main
struct ReimsLinkApp: App {
    var body: some Scene {
        WindowGroup {
            ReimsLinkWindow()
        }
        .windowResizability(.contentSize)
        .defaultSize(width: 520, height: 650)
    }
}

private struct ReimsLinkWindow: View {
    @StateObject private var model = ReimsLinkModel()
    @State private var pendingUSB: GuestUSBDevice?

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            header
            fileTransferCard
            usbCard
            footer
            DisclosureGroup("Connection details") {
                Text("Host: \(model.hostVersion) · Protocol: \(model.protocolVersion)")
                    .font(.caption).foregroundStyle(.secondary)
                if !model.connectionDetail.isEmpty {
                    Text(model.connectionDetail).font(.caption).foregroundStyle(.orange)
                }
            }
        }
        .padding(24)
        .frame(minWidth: 480, idealWidth: 520, minHeight: 600, idealHeight: 650)
        .background(Color(red: 0.055, green: 0.07, blue: 0.12))
        .preferredColorScheme(.dark)
        .task {
            while !Task.isCancelled {
                await model.refresh()
                await model.syncClipboard()
                try? await Task.sleep(for: .seconds(model.isConnected ? 10 : 4))
            }
        }
        .alert("Reims Link", isPresented: Binding(
            get: { model.errorMessage != nil },
            set: { if !$0 { model.errorMessage = nil } }
        )) {
            Button("OK") { model.errorMessage = nil }
        } message: {
            Text(model.errorMessage ?? "")
        }
        .alert("Reims Link", isPresented: Binding(
            get: { model.infoMessage != nil },
            set: { if !$0 { model.infoMessage = nil } }
        )) {
            Button("OK") { model.infoMessage = nil }
        } message: {
            Text(model.infoMessage ?? "")
        }
        .confirmationDialog(
            "Connect this USB device to macOS?",
            isPresented: Binding(get: { pendingUSB != nil }, set: { if !$0 { pendingUSB = nil } }),
            titleVisibility: .visible
        ) {
            Button("Connect to macOS", role: .destructive) {
                if let device = pendingUSB { Task { await model.toggle(device) } }
                pendingUSB = nil
            }
            Button("Cancel", role: .cancel) { pendingUSB = nil }
        } message: {
            Text("Linux will release this device while it is connected to the VM. Eject drives and save any work using it first.")
        }
    }

    private var header: some View {
        HStack(spacing: 14) {
            Image(nsImage: NSImage(named: NSImage.applicationIconName) ?? NSImage())
                .resizable().scaledToFit().frame(width: 48, height: 48)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
            VStack(alignment: .leading, spacing: 4) {
                Text("Reims Link").font(.system(size: 25, weight: .bold))
                Text(model.isConnected ? "Connected to \(model.vmName)" : "Connecting to Reims Manager on Linux…")
                    .font(.system(size: 13)).foregroundStyle(model.isConnected ? Color.green : Color.secondary)
            }
            Spacer()
            Button { Task { await model.refresh() } } label: {
                Image(systemName: "arrow.clockwise").font(.system(size: 15, weight: .semibold))
            }
            .buttonStyle(.bordered).help("Refresh connection and devices")
        }
    }

    private var fileTransferCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Linux file transfer", systemImage: "folder.badge.arrow.down")
                .font(.system(size: 16, weight: .semibold))
            Text(model.shareMessage)
                .font(.system(size: 13)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if model.locations.count > 1 {
                Picker("Shared folder", selection: $model.location) {
                    ForEach(model.locations) { item in Text(item.name).tag(item.id) }
                }.onChange(of: model.location) { value in Task { await model.browseShare(path: "") } }
            }
            HStack {
                Button { model.uploadFile() } label: { Label("Send file to Linux", systemImage: "arrow.up.doc") }
                Button { Task { await model.browseShare(path: "") } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                if model.shareURL != nil {
                    Button { model.openSharedFolder() } label: { Label("Open in Finder", systemImage: "folder") }
                }
            }
            .buttonStyle(.borderedProminent).tint(Color(red: 0.20, green: 0.48, blue: 0.98)).disabled(!model.shareAvailable)
            if model.shareURL == nil && model.shareAvailable {
                Text("Finder mounting needs the optional Samba host package. File transfers in this app still work without it.")
                    .font(.system(size: 12)).foregroundStyle(.secondary)
            }
            if !model.sharePath.isEmpty {
                Button("← Parent folder") { let parent = (model.sharePath as NSString).deletingLastPathComponent; Task { await model.browseShare(path: parent) } }.buttonStyle(.bordered)
            }
            Text("Drop files here to send them to the selected Linux folder.")
                .font(.system(size: 12)).foregroundStyle(.secondary)
            if model.transferring || model.queueCount > 0 {
                Button(model.paused ? "Resume transfers" : "Pause transfers") { model.paused.toggle() }
            }
            if model.queueCount > 0 { Text("\(model.queueCount) files queued").font(.caption) }
            if let status = model.transferStatus { Text(status).font(.system(size: 12)).foregroundStyle(.secondary) }
            Button("Run guest CPU sample") { Task { await model.benchmark() } }
                .buttonStyle(.bordered)
            DisclosureGroup("Clipboard") {
                Toggle("Sync macOS clipboard changes to Linux", isOn: $model.clipboardSync)
                HStack {
                    Button("Send to Linux") { Task { await model.sendClipboard() } }
                    Button("Get from Linux") { Task { await model.receiveClipboard() } }
                }
            }
            if !model.transferHistory.isEmpty {
                DisclosureGroup("Transfer history") {
                    ForEach(Array(model.transferHistory.enumerated()), id: \.offset) { _, item in
                        Text(item).font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            ScrollView { VStack(spacing: 6) { ForEach(model.shareEntries) { entry in
                HStack { Image(systemName: entry.is_directory ? "folder.fill" : "doc"); Text(entry.name).lineLimit(1); Spacer();
                    if entry.is_directory { Button("Open") { Task { await model.browseShare(path: entry.path) } }.buttonStyle(.bordered).controlSize(.small) }
                    else { Button("Save to Mac") { model.download(entry) }.buttonStyle(.bordered).controlSize(.small) }
                }.padding(7).background(Color.black.opacity(0.18), in: RoundedRectangle(cornerRadius: 8))
            } } }.frame(maxHeight: 210)
        }
        .padding(16)
        .background(Color.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 16))
        .onDrop(of: [UTType.fileURL], isTargeted: nil) { providers in
            guard model.shareAvailable else { return false }
            for provider in providers {
                _ = provider.loadObject(ofClass: NSURL.self) { object, _ in
                    if let url = object as? URL {
                        DispatchQueue.main.async { model.enqueue([url]) }
                    }
                }
            }
            return true
        }
    }

    private var usbCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("USB devices", systemImage: "cable.connector")
                    .font(.system(size: 16, weight: .semibold))
                Spacer()
                Text("\(model.capacity.used) / \(model.capacity.limit) connected")
                    .font(.system(size: 12)).foregroundStyle(.secondary)
            }
            if let error = model.usbError {
                Text("USB scan failed: \(error)").font(.system(size: 12)).foregroundStyle(.orange)
            } else if model.devices.isEmpty {
                Text(model.isConnected ? "No USB devices found on Linux." : "Waiting for the Linux connection…")
                    .font(.system(size: 13)).foregroundStyle(.secondary).padding(.vertical, 8)
            } else {
                ScrollView {
                    VStack(spacing: 8) {
                        ForEach(model.devices) { device in
                            usbRow(device)
                        }
                    }
                }
                .frame(maxHeight: 250)
            }
            Text("For iPhone or iPad: unlock it, connect it, then approve Trust prompts in macOS. Linux releases the device while it is connected to this VM.")
                .font(.system(size: 12)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(16)
        .background(Color.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 16))
    }

    private func usbRow(_ device: GuestUSBDevice) -> some View {
        HStack(spacing: 10) {
            Image(systemName: device.device_type == "Apple iPhone/iPad" ? "iphone" : "cable.connector")
                .foregroundStyle(device.attached ? .green : .white.opacity(0.7))
                .frame(width: 20)
            VStack(alignment: .leading, spacing: 2) {
                Text(device.description).font(.system(size: 13, weight: .medium)).lineLimit(2)
                Text(device.attached ? "Connected to this VM" : (device.available_on_host ? "Available on Linux" : "Unavailable"))
                    .font(.system(size: 11)).foregroundStyle(.secondary)
            }
            Spacer(minLength: 4)
            Button(device.attached ? "Return" : "Connect") {
                if device.attached {
                    Task { await model.toggle(device) }
                } else {
                    pendingUSB = device
                }
            }
            .buttonStyle(.bordered)
            .disabled(!device.attached && (!device.available_on_host || model.capacity.used >= model.capacity.limit) || model.busyDevice != nil || !model.isConnected)
            .controlSize(.small)
        }
        .padding(10)
        .background(Color.black.opacity(0.22), in: RoundedRectangle(cornerRadius: 11))
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 5) {
          HStack {
            Image(systemName: model.isConnected ? "lock.fill" : "exclamationmark.triangle.fill")
                .foregroundStyle(model.isConnected ? Color.green : Color.orange)
            Text(model.isConnected ? "Private connection to Reims Manager" : "Keep Reims Manager open on Linux and start this VM there")
                .font(.system(size: 11)).foregroundStyle(.secondary)
            Spacer()
            Text("Reims Link 2.0.0-2").font(.system(size: 10)).foregroundStyle(.tertiary)
          }
          if !model.isConnected {
            Text("\(model.connectionDetail) Check that the VM was restarted from the updated manager and that Reims Link has Local Network permission in System Settings → Privacy & Security.")
              .font(.system(size: 11)).foregroundStyle(.secondary)
          }
        }
    }
}
