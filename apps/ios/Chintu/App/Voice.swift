import AVFoundation
import Observation
import Speech

/// Listening and speaking. Speech becomes text on the device where iOS supports the language, otherwise at Apple.
@MainActor @Observable
final class Voice: NSObject, AVSpeechSynthesizerDelegate {
    private(set) var listening = false
    private(set) var speaking = false
    private(set) var heard = ""
    var problem: String?
    private let engine = AVAudioEngine(), speaker = AVSpeechSynthesizer()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var recognition: SFSpeechRecognitionTask?
    private var watch: Task<Void, Never>?
    private var spoken: CheckedContinuation<Void, Never>?

    override init() { super.init(); speaker.delegate = self }

    /// Listens until the owner pauses, then returns the words; nil when stopped or nothing was said.
    func listen() async -> String? {
        stop()
        guard await allowed() else { problem = "Allow the microphone and speech recognition for Chintu in Settings."; return nil }
        guard let recognizer = SFSpeechRecognizer(), recognizer.isAvailable else { problem = "Speech recognition isn't available right now."; return nil }
        do {
            let audio = AVAudioSession.sharedInstance()
            try audio.setCategory(.playAndRecord, mode: .spokenAudio, options: [.defaultToSpeaker, .allowBluetoothHFP])
            try audio.setActive(true)
            let request = SFSpeechAudioBufferRecognitionRequest()
            request.shouldReportPartialResults = true
            request.addsPunctuation = true
            request.requiresOnDeviceRecognition = recognizer.supportsOnDeviceRecognition
            let input = engine.inputNode, format = input.outputFormat(forBus: 0)
            guard format.sampleRate > 0 else { problem = "The microphone is in use by another app."; return nil }
            Voice.tap(input, format, request)
            engine.prepare()
            try engine.start()
            self.request = request
            listening = true; heard = ""
            var ended = false
            recognition = recognizer.recognitionTask(with: request) { [weak self] result, error in
                let words = result?.bestTranscription.formattedString, last = result?.isFinal ?? false || error != nil
                Task { @MainActor in
                    guard let self, self.request === request else { return }
                    if let words, !words.isEmpty { self.heard = words }
                    if last { ended = true }
                }
            }
            var pause = Pause()
            let start = ProcessInfo.processInfo.systemUptime
            while listening, self.request === request, !ended {
                try? await Task.sleep(for: .milliseconds(100))
                if Task.isCancelled { break }
                let time = ProcessInfo.processInfo.systemUptime
                pause.hear(heard, at: time)
                if pause.finished(at: time) || (heard.isEmpty && time - start > 12) { break }
            }
            let words = heard.trimmingCharacters(in: .whitespacesAndNewlines), mine = self.request === request && listening
            if self.request === request { endListening() }
            return mine && !words.isEmpty && !Task.isCancelled ? words : nil
        } catch {
            endListening()
            problem = "The microphone could not start."
            return nil
        }
    }

    /// Outside the main actor: the audio thread calls this block.
    nonisolated private static func tap(_ input: AVAudioInputNode, _ format: AVAudioFormat, _ request: SFSpeechAudioBufferRecognitionRequest) {
        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in request.append(buffer) }
    }

    private func endListening() {
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        request?.endAudio(); request = nil
        recognition?.cancel(); recognition = nil
        listening = false
    }

    private func allowed() async -> Bool {
        let speech = await withCheckedContinuation { (next: CheckedContinuation<Bool, Never>) in Voice.askSpeech(next) }
        guard speech else { return false }
        return await AVAudioApplication.requestRecordPermission()
    }
    nonisolated private static func askSpeech(_ next: CheckedContinuation<Bool, Never>) {
        SFSpeechRecognizer.requestAuthorization { next.resume(returning: $0 == .authorized) }
    }

    /// Speaks and returns when finished or stopped.
    func speak(_ text: String) async {
        quiet()
        guard !text.isEmpty else { return }
        try? AVAudioSession.sharedInstance().setCategory(.playAndRecord, mode: .spokenAudio, options: [.defaultToSpeaker, .allowBluetoothHFP])
        try? AVAudioSession.sharedInstance().setActive(true)
        speaking = true
        await withCheckedContinuation { next in spoken = next; speaker.speak(AVSpeechUtterance(string: text)) }
    }

    private func quiet() { speaker.stopSpeaking(at: .immediate); finishSpeaking() }
    private func finishSpeaking() { speaking = false; spoken?.resume(); spoken = nil }

    /// Stops listening and speaking. A task on the computer goes on.
    func stop() {
        if listening { endListening() }
        quiet()
    }
    func release() { stop(); try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation) }

    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        Task { @MainActor in if !self.speaker.isSpeaking { self.finishSpeaking() } }
    }
}
