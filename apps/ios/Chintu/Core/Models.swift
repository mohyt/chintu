import Foundation

// The gateway's own types (contracts/openapi.json, API 1.4.0). Names are the contract's, so they can be compared with it
// line by line; only what the app uses is listed, and unknown fields are ignored.

public struct Info: Codable, Sendable { public let api_version: String; public let features: [String]? }
public struct Project: Codable, Sendable, Identifiable, Hashable {
    public let project_id: String, display_name: String, execution_profiles: [String]
    public var id: String { project_id }
}
public struct Projects: Codable, Sendable { public let projects: [Project] }
public struct Provider: Codable, Sendable, Identifiable, Hashable {
    public let provider: String, available: Bool, execution_profiles: [String], models: [String]?
    public var id: String { provider }
}
public struct Capabilities: Codable, Sendable { public let providers: [Provider] }
public struct PairResponse: Codable, Sendable { public let client_id: String, token: String }

public struct ErrorDetail: Codable, Sendable { public let code: String, message: String }
public struct ErrorBody: Codable, Sendable { public let error: ErrorDetail }
public struct TaskResult: Codable, Sendable { public let summary: String, speech_text: String, error: ErrorDetail? }
public struct PendingInput: Codable, Sendable { public let question: String }
public struct ChintuTask: Codable, Sendable, Identifiable {
    public let task_id: String, provider: String, conversation_id: String?, instruction: String, state: String
    public let created_at: String, result: TaskResult?, pending_input: PendingInput?
    public var id: String { task_id }
    public var finished: Bool { ["succeeded", "failed", "cancelled", "interrupted"].contains(state) }
}
public struct TaskAccepted: Codable, Sendable { public let task: ChintuTask }
public struct TasksPage: Codable, Sendable { public let tasks: [ChintuTask], next_cursor: String? }

public struct Conversation: Codable, Sendable, Identifiable, Hashable {
    public let conversation_id: String, title: String?, project_id: String, provider: String, execution_profile: String
    public let working_directory: String, state: String, turns: Int, last_text: String?, updated_at: String, model: String?
    public var id: String { conversation_id }
}
public struct ConversationCreated: Codable, Sendable { public let conversation: Conversation }
public struct ConversationsPage: Codable, Sendable { public let conversations: [Conversation], next_cursor: String? }

public struct TaskEvent: Codable, Sendable {
    public struct Payload: Codable, Sendable { public let text: String? }
    public let event_id: Int, task_id: String, kind: String, payload: Payload
    public var ends: Bool { ["completed", "failed", "cancelled", "interrupted"].contains(kind) }
}
public struct EventsPage: Codable, Sendable { public let events: [TaskEvent] }

/// A card's field: text, or a list of texts.
public enum FieldValue: Codable, Sendable, Hashable {
    case text(String), list([String])
    public init(from decoder: Decoder) throws {
        let box = try decoder.singleValueContainer()
        if let text = try? box.decode(String.self) { self = .text(text) } else { self = .list(try box.decode([String].self)) }
    }
    public func encode(to encoder: Encoder) throws {
        var box = encoder.singleValueContainer()
        switch self { case .text(let text): try box.encode(text); case .list(let list): try box.encode(list) }
    }
    public var shown: String { switch self { case .text(let text): text; case .list(let list): list.joined(separator: ", ") } }
    public var isEmpty: Bool { switch self { case .text(let text): text.isEmpty; case .list(let list): list.isEmpty } }
}
public struct CardEntry: Codable, Sendable { public let at: String, by: String, text: String }
public struct Card: Codable, Sendable, Identifiable {
    public let card_id: String, title: String, label: String, status: String, fields: [String: FieldValue]
    public let assign_to_agent: Bool, agent: String?, result: String?, due: String?, updated_at: String, version: Int, history: [CardEntry]
    public var id: String { card_id }
}
public struct CardsPage: Codable, Sendable { public let cards: [Card], next_cursor: String?, counts: [String: Int] }
public struct LabelField: Codable, Sendable, Identifiable {
    public let name: String, title: String, type: String, required: Bool, choices: [String]
    public var id: String { name }
}
public struct CardLabel: Codable, Sendable, Identifiable {
    public let label: String, title: String, description: String, assignee: String, fields: [LabelField]
    public var id: String { label }
}
public struct CardLabels: Codable, Sendable { public let labels: [CardLabel] }
public struct DecisionPolicy: Codable, Sendable { public let needs_unlock: Bool }
public struct Decision: Codable, Sendable, Identifiable {
    public let decision_id: String, seq: Int, card_id: String?, kind: String, title: String, detail: String, state: String, policy: DecisionPolicy
    public var id: String { decision_id }
}
public struct DecisionsPage: Codable, Sendable { public let decisions: [Decision], pending: Int }

public struct AgentUse: Codable, Sendable, Identifiable {
    public let agent: String, runs: Int, succeeded: Int, failed: Int, stopped: Int, average_seconds: Double?
    public let input_tokens: Int?, output_tokens: Int?, cost_usd: Double?, accepted: Int, sent_back: Int
    public var id: String { agent }
}
public struct CardLimits: Codable, Sendable { public let runs_today: Int, runs_per_day: Int, tokens_today: Int, tokens_per_day: Int?, reached: Bool }
public struct LabelTrust: Codable, Sendable, Identifiable {
    public let label: String, title: String, agent: String, trusted: Bool, accepted_in_a_row: Int, needed: Int
    public var id: String { label + "/" + agent }
}
public struct AgentStatistics: Codable, Sendable { public let days: Int, agents: [AgentUse], limits: CardLimits?, trust: [LabelTrust] }

// What the app sends.
public struct PairRequest: Codable, Sendable { public let enrollment_secret: String, client_name: String, previous_token: String? }
public struct ConversationCreate: Codable, Sendable {
    public let conversation_id: String, project_id: String, provider: String, execution_profile: String, model: String?
}
public struct SubmitTask: Codable, Sendable {
    public let submission_key: String, project_id: String, provider: String, instruction: String, execution_profile: String
    public let conversation_id: String?, restart: String?
}
public struct CancelTask: Codable, Sendable { public let message_id: String }
public struct CardCreate: Codable, Sendable {
    public let submission_key: String, title: String, label: String, fields: [String: FieldValue], assign_to_agent: Bool, due: String?
}
public struct CardUpdate: Codable, Sendable { public let expected_version: Int; public var assign_to_agent: Bool?; public var status: String? }
public struct DecisionAnswer: Codable, Sendable { public let answer: String, unlocked: Bool, note: String? }
public struct AgentTrust: Codable, Sendable { public let label: String, agent: String, trusted: Bool }

public func agentName(_ provider: String) -> String {
    switch provider {
    case "claude-agent", "claude": "Claude Code"
    case "codex": "Codex"
    case "scripted": "Scripted demo"
    default: provider
    }
}
public func profileName(_ profile: String) -> String {
    switch profile { case "inspect": "Read only"; case "develop": "Read and write"; case "desktop": "Full access"; default: profile }
}
