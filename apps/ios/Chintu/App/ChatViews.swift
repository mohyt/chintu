import SwiftUI

struct NewChatView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let started: (Conversation) -> Void
    @State private var project = ""
    @State private var provider = ""
    @State private var profile = ""
    @State private var modelName = ""
    @State private var busy = false

    private var agent: Provider? { model.providers.first { $0.id == provider } }
    private var profiles: [String] {
        let here = model.projects.first { $0.id == project }?.execution_profiles ?? []
        return ["inspect", "develop", "desktop"].filter { here.contains($0) && agent?.execution_profiles.contains($0) == true }
    }

    var body: some View {
        Form {
            Picker("Workspace", selection: $project) { ForEach(model.projects) { Text($0.display_name).tag($0.id) } }
            Picker("Agent", selection: $provider) { ForEach(model.providers) { Text(agentName($0.id)).tag($0.id) } }
            if let models = agent?.models, models.count > 1 {
                Picker("Model", selection: $modelName) { Text("Default").tag(""); ForEach(models, id: \.self) { Text($0).tag($0) } }
            }
            Section {
                Picker("May", selection: $profile) { ForEach(profiles, id: \.self) { Text(profileName($0)).tag($0) } }
            } footer: {
                if profile == "desktop" { Text("Full access: the agent can do anything on this computer that you can.").foregroundStyle(.orange) }
                else if profiles.isEmpty { Text("This agent can't work in this workspace.") }
            }
        }
        .navigationTitle("New chat").navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) { Button("Start") { start() }.disabled(busy || !profiles.contains(profile)) }
        }
        .onAppear {
            project = model.projects.first?.id ?? ""
            provider = (model.providers.first { $0.id != "scripted" } ?? model.providers.first)?.id ?? ""
            settle()
        }
        .onChange(of: project) { settle() }
        .onChange(of: provider) { modelName = ""; settle() }
    }

    /// The least that is offered, never more than was chosen.
    private func settle() { if !profiles.contains(profile) { profile = profiles.first ?? "" } }

    private func start() {
        guard let gateway = model.gateway else { return }
        busy = true
        Task {
            defer { busy = false }
            do {
                let made: ConversationCreated = try await gateway.send("POST", "/conversations", ConversationCreate(
                    conversation_id: UUID().uuidString.lowercased(), project_id: project, provider: provider, execution_profile: profile,
                    model: modelName.isEmpty ? nil : modelName))
                dismiss(); started(made.conversation)
                await model.refresh()
            } catch { dismiss(); model.show(error) }
        }
    }
}

/// One turn at a time: send, follow the reply as it is written, keep the result.
@MainActor @Observable
final class ChatModel {
    let chat: Conversation
    private let gateway: Gateway
    private(set) var turns: [ChintuTask] = []
    private(set) var live = LiveReply()
    private(set) var running: ChintuTask?
    private(set) var sending = false
    private(set) var loaded = false
    /// Words that could not continue the saved session; the owner chooses how to go on.
    var held: String?
    private var unsent: (words: String, restart: String?, key: String)?

    init(chat: Conversation, gateway: Gateway) { self.chat = chat; self.gateway = gateway }

    func load() async throws {
        var found: [ChintuTask] = [], cursor: String?
        repeat {
            let page: TasksPage = try await gateway.get("/conversations/\(chat.id)/tasks", cursor.map { ["limit": "100", "cursor": $0] } ?? ["limit": "100"])
            found += page.tasks; cursor = page.next_cursor
        } while cursor != nil && found.count < 1000
        turns = found.filter(\.finished); running = found.last { !$0.finished }; loaded = true
    }

    /// Sends the words and returns the finished turn. A retry after a lost answer uses the same key, so nothing runs twice.
    func send(_ words: String, restart: String? = nil) async throws -> ChintuTask? {
        guard running == nil, !sending else { return nil }
        sending = true
        defer { sending = false }
        if unsent?.words != words || unsent?.restart != restart { unsent = (words, restart, UUID().uuidString.lowercased()) }
        do {
            let answer: TaskAccepted = try await gateway.send("POST", "/tasks", SubmitTask(
                submission_key: unsent!.key, project_id: chat.project_id, provider: chat.provider, instruction: words,
                execution_profile: chat.execution_profile, conversation_id: chat.id, restart: restart))
            unsent = nil; live = LiveReply(); running = answer.task
        } catch let error as GatewayError where error.code == "session_unavailable" { held = words; return nil }
        return try await follow()
    }

    /// Follows the running turn to its end, through lost connections.
    func follow() async throws -> ChintuTask? {
        guard let task = running else { return nil }
        var failures = 0
        while !Task.isCancelled {
            do {
                for try await event in gateway.events(task: task.id, after: live.lastEvent) {
                    live.add(event); failures = 0
                    if live.ended { break }
                }
            } catch { failures += 1 }
            try Task.checkCancellation()
            do {
                let now: ChintuTask = try await gateway.get("/tasks/\(task.id)")
                if now.finished { turns.append(now); running = nil; live = LiveReply(); return now }
                running = now
            } catch let error as GatewayError { throw error } catch { failures += 1; if failures > 20 { throw error } }
            try await Task.sleep(for: .seconds(min(1 + failures, 10)))
        }
        return nil
    }

    func cancel() async throws {
        guard let task = running else { return }
        let _: TaskAccepted = try await gateway.send("POST", "/tasks/\(task.id)/cancel", CancelTask(message_id: UUID().uuidString.lowercased()))
    }
}

struct ChatView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var phase
    let chat: Conversation
    @State private var talk: ChatModel?
    @State private var voice = Voice()
    @State private var draft = ""
    @State private var handsFree: Task<Void, Never>?
    @FocusState private var typing: Bool

    var body: some View {
        ScrollViewReader { scroll in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14) {
                    ForEach(talk?.turns ?? []) { turn in
                        said(turn.instruction)
                        reply(turn.result?.summary ?? "", failed: turn.state != "succeeded")
                    }
                    if let running = talk?.running {
                        said(running.instruction)
                        if let text = talk?.live.text, !text.isEmpty { reply(text) }
                        HStack { ProgressView(); Text(status(running)).font(.footnote).foregroundStyle(.secondary).lineLimit(2) }
                    }
                    if voice.listening { Text(voice.heard.isEmpty ? "Listening…" : voice.heard).italic().foregroundStyle(.secondary) }
                    if talk?.loaded == true, talk?.turns.isEmpty == true, talk?.running == nil { Text("Say or type what you need.").foregroundStyle(.secondary) }
                    Color.clear.frame(height: 1).id("end")
                }.padding().frame(maxWidth: 760).frame(maxWidth: .infinity)
            }
            .onChange(of: talk?.live.text) { scroll.scrollTo("end", anchor: .bottom) }
            .onChange(of: talk?.turns.count) { withAnimation { scroll.scrollTo("end", anchor: .bottom) } }
        }
        .safeAreaInset(edge: .bottom) { bar }
        .navigationTitle(chat.title ?? "New chat").navigationBarTitleDisplayMode(.inline)
        .task(id: phase == .active) { if phase == .active, handsFree == nil { await open() } }
        .onDisappear { endVoice() }
        .alert("Chintu", isPresented: Binding(get: { voice.problem != nil }, set: { if !$0 { voice.problem = nil } })) { Button("OK") {} } message: { Text(voice.problem ?? "") }
        .confirmationDialog("This chat's session can't be continued", isPresented: Binding(get: { talk?.held != nil }, set: { if !$0 { talk?.held = nil } }), titleVisibility: .visible) {
            Button("Start again with a recap") { again("recap") }
            Button("Start fresh") { again("fresh") }
        } message: { Text("The agent can start a new session in this chat.") }
    }

    private func said(_ text: String) -> some View {
        Text(text).padding(12).background(.tint.opacity(0.18), in: .rect(cornerRadius: 16)).frame(maxWidth: .infinity, alignment: .trailing).textSelection(.enabled)
    }
    private func reply(_ text: String, failed: Bool = false) -> some View {
        Text((try? AttributedString(markdown: text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(text))
            .foregroundStyle(failed ? AnyShapeStyle(.orange) : AnyShapeStyle(.primary)).textSelection(.enabled)
            .contextMenu {
                Button("Speak", systemImage: "speaker.wave.2") { Task { await voice.speak(text) } }
                Button("Copy", systemImage: "doc.on.doc") { UIPasteboard.general.string = text }
            }
    }
    private func status(_ task: ChintuTask) -> String {
        if let question = task.pending_input?.question { return question }
        switch task.state {
        case "queued": return "Waiting for its turn…"
        case "cancelling": return "Stopping…"
        default: return talk?.live.step.isEmpty == false ? talk!.live.step : "Working…"
        }
    }

    private var bar: some View {
        HStack(alignment: .bottom, spacing: 10) {
            TextField("Message", text: $draft, axis: .vertical).lineLimit(1...6).textFieldStyle(.roundedBorder).focused($typing)
            if handsFree != nil {
                Button("End voice", systemImage: "stop.circle.fill") { endVoice() }.tint(.red)
            } else if talk?.running != nil {
                Button("Stop the agent", systemImage: "stop.fill") { attempt { try await talk?.cancel() } }
            } else if draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                Button("Talk", systemImage: "mic.fill") { startVoice() }.disabled(talk?.loaded != true)
            } else {
                Button("Send", systemImage: "arrow.up.circle.fill") { sendDraft() }.disabled(talk?.loaded != true || talk?.sending == true)
            }
        }.labelStyle(.iconOnly).font(.title2).padding(10).background(.bar)
    }

    private func attempt(_ work: @escaping () async throws -> Void) { Task { do { try await work() } catch { model.show(error) } } }

    private func open() async {
        if talk == nil, let gateway = model.gateway { talk = ChatModel(chat: chat, gateway: gateway) }
        guard let talk, !talk.sending else { return }
        do { try await talk.load(); _ = try await talk.follow() } catch { model.show(error) }
    }
    private func sendDraft() {
        let words = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        draft = ""; typing = false
        Task {
            do { _ = try await talk?.send(words) } catch {
                if talk?.running == nil, draft.isEmpty { draft = words }   // not sent: the words come back
                model.show(error)
            }
        }
    }
    private func again(_ how: String) {
        guard let words = talk?.held else { return }
        talk?.held = nil
        attempt { _ = try await talk?.send(words, restart: how) }
    }

    /// Hands-free: listen, send, speak the answer, listen again, until the owner stops or says nothing.
    private func startVoice() {
        typing = false
        handsFree = Task {
            while !Task.isCancelled, let words = await voice.listen() {
                do {
                    guard let turn = try await talk?.send(words), !Task.isCancelled else { break }
                    await voice.speak(turn.result?.speech_text ?? "")
                } catch { model.show(error); break }
            }
            voice.release(); handsFree = nil
        }
    }
    private func endVoice() { handsFree?.cancel(); handsFree = nil; voice.release() }
}
