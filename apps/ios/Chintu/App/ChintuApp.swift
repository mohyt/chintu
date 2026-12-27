import SwiftUI

@main
struct ChintuApp: App {
    @State private var model = AppModel()
    var body: some Scene { WindowGroup { RootView().environment(model).tint(.teal) } }
}

/// iPhone shows one column at a time, iPad the list beside the chat or card.
struct RootView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var phase
    @State private var place: Place?
    @State private var sheet: Sheet?

    enum Place: Hashable { case chat(Conversation), board, agents }
    enum Sheet: String, Identifiable { case pair, newChat, computers; var id: String { rawValue } }

    var body: some View {
        @Bindable var model = model
        NavigationSplitView {
            Group { if model.computer == nil { welcome } else { list } }
                .navigationTitle(model.computer?.name ?? "Chintu")
                .toolbar {
                    if model.computer != nil {
                        ToolbarItem(placement: .topBarLeading) { Button("Computers", systemImage: "desktopcomputer") { sheet = .computers } }
                        ToolbarItem(placement: .topBarTrailing) { Button("New chat", systemImage: "square.and.pencil") { sheet = .newChat } }
                    }
                }
        } detail: {
            NavigationStack {
                switch place {
                case .chat(let chat): ChatView(chat: chat).id(chat.id)
                case .board: BoardView()
                case .agents: AgentsView()
                case nil where model.computer == nil: welcome   // an iPad held upright hides the list
                case nil: ContentUnavailableView("Choose a chat", systemImage: "bubble.left.and.bubble.right")
                }
            }
        }
        .sheet(item: $sheet) { which in
            NavigationStack {
                switch which {
                case .pair: PairView()
                case .computers: ComputersView()
                case .newChat: NewChatView { place = .chat($0) }
                }
            }
        }
        .alert("Chintu", isPresented: Binding(get: { model.problem != nil }, set: { if !$0 { model.problem = nil } })) { Button("OK") {} } message: {
            Text(model.problem ?? "")
        }
        .onChange(of: model.computer?.id) { place = nil }
        .task(id: "\(model.computer?.id ?? "")/\(phase == .active)") { if phase == .active { await model.refresh() } }
    }

    private var welcome: some View {
        ContentUnavailableView {
            Label("Connect a computer", systemImage: "desktopcomputer")
        } description: {
            Text("Turn on Tailscale on this device. On the computer, open Chintu and choose Show pairing QR.")
        } actions: { Button("Scan the code") { sheet = .pair }.buttonStyle(.borderedProminent) }
    }

    private var list: some View {
        List(selection: $place) {
            if model.boardOn {
                Section {
                    Label("Cards", systemImage: "rectangle.stack").badge(model.pending).tag(Place.board)
                    Label("Agents", systemImage: "chart.bar").tag(Place.agents)
                }
            }
            Section("Chats") {
                ForEach(model.chats) { chat in
                    VStack(alignment: .leading, spacing: 3) {
                        Text(chat.title ?? "New chat").lineLimit(1)
                        Text([agentName(chat.provider), profileName(chat.execution_profile), ago(chat.updated_at)].joined(separator: " · "))
                            .font(.caption).foregroundStyle(.secondary)
                    }.tag(Place.chat(chat))
                }
                if model.chats.isEmpty { Text(model.loading ? "Loading…" : "No chats yet.").foregroundStyle(.secondary) }
            }
        }.refreshable { await model.refresh() }
    }
}

func ago(_ stamp: String) -> String { when(stamp)?.formatted(.relative(presentation: .named)) ?? "" }
