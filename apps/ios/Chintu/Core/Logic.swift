import Foundation

/// The reply while it is being written: finished blocks, the block still streaming, and the last tool step.
public struct LiveReply: Sendable, Equatable {
    public private(set) var blocks: [String] = [], streaming = "", step = "", lastEvent = 0, ended = false
    public init() {}
    public var text: String { (blocks + (streaming.isEmpty ? [] : [streaming])).joined(separator: "\n\n") }

    public mutating func add(_ event: TaskEvent) {
        guard event.event_id > lastEvent else { return }   // sent again after a reconnect
        lastEvent = event.event_id
        let words = event.payload.text ?? ""
        switch event.kind {
        case "output_delta": streaming += words
        case "output": blocks.append(words); streaming = ""   // the finished block replaces its pieces
        case "progress": step = words
        default: if event.ends { ended = true }
        }
    }
}

public enum Column: String, CaseIterable, Sendable {
    case waiting = "Waiting on you", active = "In progress", backlog = "Backlog", failed = "Failed", done = "Done"
    public static func of(_ status: String) -> Column {
        switch status {
        case "waiting", "review": .waiting
        case "claimed", "running": .active
        case "failed": .failed
        case "done": .done
        default: .backlog
        }
    }
}

public enum Cards {
    public static func validDay(_ text: String) -> Bool {
        let parts = text.split(separator: "-", omittingEmptySubsequences: false)
        guard parts.map(\.count) == [4, 2, 2], let year = Int(parts[0]), let month = Int(parts[1]), let day = Int(parts[2]) else { return false }
        return DateComponents(calendar: Calendar(identifier: .gregorian), year: year, month: month, day: day).isValidDate
    }
    /// The first required field that is still empty, or nil.
    public static func missing(_ label: CardLabel, _ values: [String: FieldValue]) -> LabelField? {
        label.fields.first { $0.required && (values[$0.name]?.isEmpty ?? true) }
    }
    public static func question(_ kind: String) -> String {
        switch kind {
        case "accept_result": "Accept the result"
        case "trust_label": "Stop asking about this kind of card"
        default: "Add this card"
        }
    }
}

/// When a spoken sentence is finished: a pause after at least one word.
public struct Pause: Sendable {
    public let seconds: Double
    public private(set) var words = "", heardAt: Double?
    public init(seconds: Double = 1.6) { self.seconds = seconds }
    public mutating func hear(_ text: String, at time: Double) { if text != words { words = text; heardAt = time } }
    public func finished(at time: Double) -> Bool {
        guard let heardAt, !words.trimmingCharacters(in: .whitespaces).isEmpty else { return false }
        return time - heardAt >= seconds
    }
}

public func when(_ stamp: String) -> Date? {
    let format = ISO8601DateFormatter()
    format.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    // Stamps carry microseconds; the formatter reads milliseconds.
    let short = stamp.replacingOccurrences(of: #"(\.\d{3})\d+"#, with: "$1", options: .regularExpression)
    if let date = format.date(from: short) { return date }
    format.formatOptions = [.withInternetDateTime]
    return format.date(from: short)
}
