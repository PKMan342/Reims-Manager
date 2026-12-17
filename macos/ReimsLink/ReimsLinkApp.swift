import AppKit
import Network
import SwiftUI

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
    let vm: String?
    let state: String?
    let share_url: String?
    let devices: [GuestUSBDevice]?
    let capacity: Capacity?
    let message: String?
    let error: String?

    struct Capacity: Decodable {
        let used: Int
        let limit: Int
    }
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
        connection.stateUpdateHandler = { [weak self] state in
            guard let self else { return }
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
    }

    private func receiveNext() {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 8192) { [weak self] data, _, complete, error in
            guard let self else { return }
            if let error { self.finish(.failure(error)); return }
            if let data { self.received.append(data) }
            if self.received.count > 65536 {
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
    static func request(_ action: String, id: String? = nil) async throws -> GuestLinkReply {
        var object: [String: String] = ["action": action]
        if let id { object["id"] = id }
        let data = try JSONSerialization.data(withJSONObject: object) + Data([10])
        let connection = NWConnection(host: linkHost, port: linkPort, using: .tcp)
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
    @Published var isConnected = false
    @Published var busyDevice: String?
    @Published var errorMessage: String?
    @Published var infoMessage: String?

    func refresh() async {
        do {
            let reply = try await ReimsLinkClient.request("status")
            vmName = reply.vm ?? "macOS VM"
            devices = reply.devices ?? []
            if let newCapacity = reply.capacity { capacity = newCapacity }
            shareURL = reply.share_url
            isConnected = true
        } catch {
            let wasConnected = isConnected
            isConnected = false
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
        }
        .padding(24)
        .frame(minWidth: 480, idealWidth: 520, minHeight: 600, idealHeight: 650)
        .background(Color(red: 0.055, green: 0.07, blue: 0.12))
        .preferredColorScheme(.dark)
        .task {
            while !Task.isCancelled {
                await model.refresh()
                try? await Task.sleep(for: .seconds(6))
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
            Text("Open the shared folder to move files between macOS and Linux. Drag files in either direction in Finder.")
                .font(.system(size: 13)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Button(action: model.openSharedFolder) {
                Label("Open Linux shared folder", systemImage: "arrow.left.arrow.right")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent).tint(Color(red: 0.20, green: 0.48, blue: 0.98))
            if model.shareURL == nil {
                Text("Set a shared folder for this VM in Reims Manager on Linux first.")
                    .font(.system(size: 12)).foregroundStyle(.orange)
            }
        }
        .padding(16)
        .background(Color.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 16))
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
            if model.devices.isEmpty {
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
        HStack {
            Image(systemName: model.isConnected ? "lock.fill" : "exclamationmark.triangle.fill")
                .foregroundStyle(model.isConnected ? Color.green : Color.orange)
            Text(model.isConnected ? "Private connection to Reims Manager" : "Keep Reims Manager open on Linux and start this VM there")
                .font(.system(size: 11)).foregroundStyle(.secondary)
            Spacer()
            Text("Reims Link 1.0.3-3").font(.system(size: 10)).foregroundStyle(.tertiary)
        }
    }
}
