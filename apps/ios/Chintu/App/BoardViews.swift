import SwiftUI

struct BoardView: View {
    @Environment(AppModel.self) private var model
    @State private var cards: [Card] = []
    @State private var decisions: [Decision] = []
    @State private var counts: [String: Int] = [:]
    @State private var adding = false
    @State private var loaded = false

    var body: some View {
        List {
            if !decisions.isEmpty {
                Section("Your decision · \(decisions.count)") { ForEach(decisions) { DecisionRow(decision: $0) { await load() } } }
            }
            ForEach(Column.allCases, id: \.self) { column in
                let rows = cards.filter { Column.of($0.status) == column }
                if !rows.isEmpty {
                    Section(column.rawValue) {
                        ForEach(rows) { card in
                            NavigationLink { CardView(id: card.id) } label: {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(card.title).lineLimit(2)
                                    Text([card.label, card.assign_to_agent ? "for an agent" : "for you", ago(card.updated_at)].joined(separator: " · ")).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                }
            }
            if loaded, cards.isEmpty, decisions.isEmpty { Text("No cards yet.").foregroundStyle(.secondary) }
        }
        .navigationTitle("Cards")
        .toolbar { Button("Add card", systemImage: "plus") { adding = true } }
        .sheet(isPresented: $adding, onDismiss: { Task { await load() } }) { NavigationStack { AddCardView() } }
        .refreshable { await load() }
        .onAppear { Task { await load() } }
    }

    private func load() async {
        guard let gateway = model.gateway else { return }
        do {
            async let page: CardsPage = gateway.get("/cards", ["limit": "200"])
            async let open: DecisionsPage = gateway.get("/decisions", ["state": "pending", "limit": "50"])
            (cards, decisions) = try await (page.cards, open.decisions)
            loaded = true
        } catch { model.show(error) }
    }
}

struct DecisionRow: View {
    @Environment(AppModel.self) private var model
    let decision: Decision, answered: () async -> Void
    @State private var busy = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(decision.title).font(.headline)
            Text(decision.detail).font(.subheadline).lineLimit(8)
            Text(Cards.question(decision.kind)).font(.caption).foregroundStyle(.secondary)
            HStack {
                if let card = decision.card_id { NavigationLink("Read it all") { CardView(id: card) }.fixedSize() }
                Spacer()
                Button("Deny", role: .destructive) { answer(false) }
                Button("Approve") { answer(true) }.buttonStyle(.borderedProminent)
            }.buttonStyle(.bordered).disabled(busy)
        }.padding(.vertical, 4)
    }
    private func answer(_ yes: Bool) {
        busy = true
        Task { _ = await model.answer(decision, yes); busy = false; await answered() }
    }
}

struct CardView: View {
    @Environment(AppModel.self) private var model
    let id: String
    @State private var card: Card?
    @State private var decision: Decision?
    @State private var note = ""

    var body: some View {
        List {
            if let card {
                Section {
                    Text(card.title).font(.title3.bold())
                    LabeledContent("Status", value: Column.of(card.status).rawValue)
                    LabeledContent("Kind", value: card.label)
                    if let agent = card.agent { LabeledContent("Agent", value: agentName(agent)) }
                    if let due = card.due { LabeledContent("Due", value: due) }
                    Toggle("For an agent", isOn: Binding(get: { card.assign_to_agent }, set: { on in
                        change(CardUpdate(expected_version: card.version, assign_to_agent: on)) }))
                }
                if let decision { Section("Your decision") { DecisionRow(decision: decision) { await load() } } }
                ForEach(card.fields.keys.sorted(), id: \.self) { name in
                    Section(name.replacingOccurrences(of: "_", with: " ").capitalized) { Text(card.fields[name]?.shown ?? "").textSelection(.enabled) }
                }
                if let result = card.result, !result.isEmpty {
                    Section("Result") {
                        Text(result).textSelection(.enabled)
                        ShareLink(item: result)
                    }
                }
                if let decision, decision.kind == "accept_result" {
                    Section("Ask for changes") {
                        TextField("What should change?", text: $note, axis: .vertical)
                        Button("Send back") { sendBack(decision) }.disabled(note.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
                Section {
                    if card.status != "backlog" { Button("Move to the backlog") { change(CardUpdate(expected_version: card.version, status: "backlog")) } }
                    if card.status != "done" { Button("Mark done") { change(CardUpdate(expected_version: card.version, status: "done")) } }
                }
                Section("History") {
                    ForEach(Array(card.history.enumerated().reversed()), id: \.offset) { _, entry in
                        VStack(alignment: .leading) { Text(entry.text); Text("\(entry.by) · \(ago(entry.at))").font(.caption).foregroundStyle(.secondary) }
                    }
                }
            } else { ProgressView() }
        }
        .navigationTitle("Card").navigationBarTitleDisplayMode(.inline)
        .refreshable { await load() }
        .task { await load() }
    }

    private func load() async {
        guard let gateway = model.gateway else { return }
        do {
            async let one: Card = gateway.get("/cards/\(id)")
            async let open: DecisionsPage = gateway.get("/decisions", ["state": "pending", "limit": "50"])
            let found = try await (one, open)
            card = found.0; decision = found.1.decisions.first { $0.card_id == id }
        } catch { model.show(error) }
    }
    private func change(_ update: CardUpdate) {
        guard let gateway = model.gateway else { return }
        Task { do { card = try await gateway.send("PATCH", "/cards/\(id)", update) } catch { model.show(error) }; await load() }
    }
    /// Denying with a note keeps the note for the agent; ticking the card again lets it work with it.
    private func sendBack(_ decision: Decision) {
        guard let gateway = model.gateway else { return }
        Task {
            guard await model.answer(decision, false, note: note) else { return }
            note = ""
            do {
                let now: Card = try await gateway.get("/cards/\(id)")
                let _: Card = try await gateway.send("PATCH", "/cards/\(id)", CardUpdate(expected_version: now.version, assign_to_agent: true))
            } catch { model.show(error) }
            await load()
        }
    }
}

struct AddCardView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var labels: [CardLabel] = []
    @State private var chosen = "task"
    @State private var title = ""
    @State private var due = ""
    @State private var problem = ""
    @State private var values: [String: FieldValue] = [:]
    @State private var assign = false
    @State private var busy = false
    @State private var key = UUID().uuidString.lowercased()

    private var label: CardLabel? { labels.first { $0.id == chosen } }

    var body: some View {
        Form {
            Section {
                TextField("What needs doing?", text: $title, axis: .vertical)
                Picker("Kind", selection: $chosen) { ForEach(labels) { Text($0.title).tag($0.id) } }
            } footer: { Text(label?.description ?? "") }
            ForEach(label?.fields ?? []) { field in
                Section(field.title + (field.required ? " · required" : "")) { input(field) }
            }
            Section {
                Toggle("For an agent", isOn: $assign).disabled(label?.assignee == "person")
                TextField("Due, YYYY-MM-DD", text: $due).keyboardType(.numbersAndPunctuation)
            }
            if !problem.isEmpty { Text(problem).foregroundStyle(.orange) }
        }
        .navigationTitle("Add card").navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) { Button("Add") { add() }.disabled(busy || label == nil) }
        }
        .task {
            guard let gateway = model.gateway else { return }
            do { let found: CardLabels = try await gateway.get("/labels"); labels = found.labels; settle() } catch { problem = model.explain(error) }
        }
        .onChange(of: chosen) { values = [:]; settle() }
    }

    private func settle() { assign = label?.assignee == "agent" }

    @ViewBuilder private func input(_ field: LabelField) -> some View {
        if field.type == "list", !field.choices.isEmpty {
            NavigationLink { ChoiceList(field: field, chosen: list(field.name)) } label: {
                Text(values[field.name].flatMap { $0.isEmpty ? nil : $0.shown } ?? "Choose…").lineLimit(3)
            }
        } else if field.type == "list" {
            TextField("Separated by commas", text: Binding(get: { typed[field.name] ?? "" }, set: { text in
                typed[field.name] = text
                values[field.name] = .list(text.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty })
            }))
        } else {
            TextField(field.type == "date" ? "YYYY-MM-DD" : "", text: Binding(get: { values[field.name]?.shown ?? "" }, set: { values[field.name] = .text($0) }), axis: .vertical)
        }
    }
    @State private var typed: [String: String] = [:]
    private func list(_ name: String) -> Binding<[String]> {
        Binding(get: { if case .list(let found) = values[name] { found } else { [] } }, set: { values[name] = .list($0) })
    }

    private func add() {
        guard let gateway = model.gateway, let label else { return }
        let name = title.trimmingCharacters(in: .whitespacesAndNewlines)
        if name.isEmpty { problem = "Give the card a title."; return }
        if let field = Cards.missing(label, values) { problem = "Fill in \(field.title)."; return }
        if !due.isEmpty, !Cards.validDay(due) { problem = "Write the due date as YYYY-MM-DD."; return }
        busy = true; problem = ""
        Task {
            defer { busy = false }
            do {
                // The same key on a second try, so a lost answer never makes a second card.
                let _: Card = try await gateway.send("POST", "/cards", CardCreate(submission_key: key, title: name, label: label.id,
                    fields: values.filter { !$0.value.isEmpty }, assign_to_agent: assign, due: due.isEmpty ? nil : due))
                dismiss()
            } catch {
                if error is GatewayError { key = UUID().uuidString.lowercased() }   // refused, so a corrected card is a new one
                problem = model.explain(error)
            }
        }
    }
}

struct ChoiceList: View {
    let field: LabelField
    @Binding var chosen: [String]
    @State private var search = ""
    var body: some View {
        List(field.choices.filter { search.isEmpty || $0.localizedCaseInsensitiveContains(search) }, id: \.self) { choice in
            Button { if let at = chosen.firstIndex(of: choice) { chosen.remove(at: at) } else { chosen.append(choice) } } label: {
                HStack { Text(choice); Spacer(); if chosen.contains(choice) { Image(systemName: "checkmark") } }
            }
        }.searchable(text: $search).navigationTitle(field.title)
    }
}

struct AgentsView: View {
    @Environment(AppModel.self) private var model
    @State private var found: AgentStatistics?

    var body: some View {
        List {
            if let limits = found?.limits {
                Section("Cards today") {
                    LabeledContent("Runs", value: "\(limits.runs_today) of \(limits.runs_per_day)")
                    LabeledContent("Tokens", value: limits.tokens_today.formatted() + (limits.tokens_per_day.map { " of " + $0.formatted() } ?? ""))
                    if limits.reached { Text("The limit is reached. Other cards wait until tomorrow; your chats go on.").foregroundStyle(.orange) }
                }
            }
            ForEach(found?.agents ?? []) { agent in
                Section(agentName(agent.agent)) {
                    LabeledContent("Runs in \(found?.days ?? 30) days", value: "\(agent.runs)")
                    LabeledContent("Finished, failed, stopped", value: "\(agent.succeeded), \(agent.failed), \(agent.stopped)")
                    LabeledContent("Tokens in, out", value: [agent.input_tokens, agent.output_tokens].map { $0?.formatted() ?? "not reported" }.joined(separator: ", "))
                    if let cost = agent.cost_usd { LabeledContent("At API prices, not a bill", value: cost.formatted(.currency(code: "USD"))) }
                    LabeledContent("Accepted, sent back", value: "\(agent.accepted), \(agent.sent_back)")
                }
            }
            if let trust = found?.trust, !trust.isEmpty {
                Section("Results that wait for you") {
                    ForEach(trust) { row in
                        VStack(alignment: .leading, spacing: 6) {
                            Text("\(row.title) · \(agentName(row.agent))")
                            if row.trusted { Button("Finishes without asking. Ask me again") { distrust(row) } }
                            else { Text("Asks you. \(row.accepted_in_a_row) of \(row.needed) accepted in a row").font(.caption).foregroundStyle(.secondary) }
                        }
                    }
                }
            }
            if found?.agents.isEmpty == true { Text("No agent has run yet.").foregroundStyle(.secondary) }
        }
        .navigationTitle("Agents")
        .refreshable { await load() }
        .task { await load() }
    }
    private func load() async {
        guard let gateway = model.gateway else { return }
        do { found = try await gateway.get("/agents") } catch { model.show(error) }
    }
    private func distrust(_ row: LabelTrust) {
        guard let gateway = model.gateway else { return }
        Task { do { found = try await gateway.send("POST", "/agents/trust", AgentTrust(label: row.label, agent: row.agent, trusted: false)) } catch { model.show(error) } }
    }
}
