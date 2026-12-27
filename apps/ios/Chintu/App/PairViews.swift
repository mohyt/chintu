import AVFoundation
import SwiftUI

struct PairView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var typed = ""
    @State private var busy = false
    @State private var camera = AVCaptureDevice.authorizationStatus(for: .video)

    var body: some View {
        Form {
            Section {
                if camera == .authorized {
                    Scanner { pair($0) }.frame(height: 280).listRowInsets(EdgeInsets())
                } else if camera == .notDetermined {
                    Button("Use the camera") { Task { _ = await AVCaptureDevice.requestAccess(for: .video); camera = AVCaptureDevice.authorizationStatus(for: .video) } }
                } else { Text("Camera access is off for Chintu in Settings. You can paste the code instead.") }
            } footer: { Text("On the computer, open Chintu and choose Show pairing QR. The code works once, for ten minutes.") }
            Section("Or paste the code") {
                TextField("From chintu-desktop pairing-code", text: $typed, axis: .vertical).textInputAutocapitalization(.never).autocorrectionDisabled()
                Button("Pair") { pair(typed) }.disabled(typed.isEmpty || busy)
            }
            if busy { ProgressView("Pairing…") }
        }
        .navigationTitle("Pair a computer").navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
    }

    private func pair(_ text: String) {
        guard !busy else { return }
        busy = true
        Task {
            let done = await model.pair(text)
            busy = false
            // The alert belongs to the page below, so the sheet closes either way.
            dismiss()
            if done { await model.refresh() }
        }
    }
}

struct Scanner: UIViewControllerRepresentable {
    let found: (String) -> Void
    func makeUIViewController(context: Context) -> ScannerController { ScannerController(found: found) }
    func updateUIViewController(_ controller: ScannerController, context: Context) {}
}

final class ScannerController: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
    private let session = AVCaptureSession(), found: (String) -> Void
    private let queue = DispatchQueue(label: "chintu.scanner")
    private var layer: AVCaptureVideoPreviewLayer?
    private var last = ""
    init(found: @escaping (String) -> Void) { self.found = found; super.init(nibName: nil, bundle: nil) }
    required init?(coder: NSCoder) { nil }

    override func viewDidLoad() {
        super.viewDidLoad()
        guard let device = AVCaptureDevice.default(for: .video), let input = try? AVCaptureDeviceInput(device: device), session.canAddInput(input) else { return }
        session.addInput(input)
        let output = AVCaptureMetadataOutput()
        guard session.canAddOutput(output) else { return }
        session.addOutput(output)
        output.setMetadataObjectsDelegate(self, queue: .main)
        output.metadataObjectTypes = [.qr]
        let preview = AVCaptureVideoPreviewLayer(session: session)
        preview.videoGravity = .resizeAspectFill
        view.layer.addSublayer(preview)
        layer = preview
        queue.async { [session] in session.startRunning() }
    }
    override func viewDidLayoutSubviews() { super.viewDidLayoutSubviews(); layer?.frame = view.bounds }
    override func viewDidDisappear(_ animated: Bool) { super.viewDidDisappear(animated); queue.async { [session] in session.stopRunning() } }
    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject], from connection: AVCaptureConnection) {
        guard let text = (objects.first as? AVMetadataMachineReadableCodeObject)?.stringValue, text != last else { return }
        last = text
        found(text)
    }
}

struct ComputersView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var leaving: Computer?

    var body: some View {
        List {
            Section {
                ForEach(model.computers) { one in
                    Button { model.select(one); dismiss() } label: {
                        HStack { Text(one.name); Spacer(); if one == model.computer { Image(systemName: "checkmark") } }
                    }.swipeActions { Button("Forget", role: .destructive) { leaving = one } }
                }
            } footer: { Text("Swipe a computer to forget it.") }
            NavigationLink("Pair another computer") { PairView() }
        }
        .navigationTitle("Computers").navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        .confirmationDialog("Forget \(leaving?.name ?? "")?", isPresented: Binding(get: { leaving != nil }, set: { if !$0 { leaving = nil } }), titleVisibility: .visible) {
            Button("Forget", role: .destructive) { if let one = leaving { Task { await model.forget(one) } } }
        } message: { Text("You need a new code to connect again. Chats stay on the computer.") }
    }
}
