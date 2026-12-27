import Foundation

public struct GatewayError: LocalizedError, Sendable {
    public let status: Int, code: String, message: String
    public var errorDescription: String? { message.isEmpty ? "The computer answered \(code)." : message }
}

/// What the QR code on the computer holds. It works once and for ten minutes.
public struct PairingCode: Sendable, Equatable {
    public let url: String, name: String, secret: String

    public init(_ text: String) throws {
        struct Raw: Decodable { let chintu: Int, url: String, name: String?, secret: String }
        guard let raw = try? JSONDecoder().decode(Raw.self, from: Data(text.utf8)), raw.chintu == 1 else {
            throw GatewayError(status: 0, code: "not_a_code", message: "That is not a Chintu pairing code.")
        }
        url = try Gateway.checked(raw.url); secret = raw.secret
        name = raw.name.flatMap { $0.isEmpty ? nil : $0 } ?? "Computer"
    }
}

/// The gateway on one computer, over Tailscale HTTPS. TLS is checked by the system, and redirects are refused, so the
/// token goes nowhere else.
public struct Gateway: Sendable {
    public let base: String, token: String?
    static let limit = 1_048_576

    public init(base: String, token: String?) throws { self.base = try Gateway.checked(base); self.token = token }

    public static func checked(_ address: String) throws -> String {
        guard let parts = URLComponents(string: address.trimmingCharacters(in: .whitespacesAndNewlines)), parts.scheme?.lowercased() == "https",
              let host = parts.host?.lowercased(), host.hasSuffix(".ts.net"), parts.user == nil, parts.password == nil, parts.query == nil,
              parts.fragment == nil, parts.path.isEmpty || parts.path == "/", parts.port == nil || parts.port == 443 else {
            throw GatewayError(status: 0, code: "bad_address", message: "Use your computer's private https://….ts.net address.")
        }
        return "https://" + host
    }

    final class NoRedirect: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
    }
    static let session: URLSession = {
        let setup = URLSessionConfiguration.ephemeral
        setup.timeoutIntervalForRequest = 45
        setup.httpCookieStorage = nil
        setup.urlCache = nil
        return URLSession(configuration: setup, delegate: NoRedirect(), delegateQueue: nil)
    }()

    func request(_ method: String, _ path: String, _ query: [String: String], _ body: Data?) throws -> URLRequest {
        var parts = URLComponents(string: base)!
        parts.path = "/api/v1" + path
        if !query.isEmpty { parts.queryItems = query.sorted { $0.key < $1.key }.map { URLQueryItem(name: $0.key, value: $0.value) } }
        // "+" is a space to the gateway, so it must be escaped too.
        parts.percentEncodedQuery = parts.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        guard let url = parts.url else { throw GatewayError(status: 0, code: "bad_address", message: "Bad address.") }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("1", forHTTPHeaderField: "X-Chintu-Protocol")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let token { request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization") }
        if let body {
            request.httpBody = body
            request.setValue("application/json; charset=utf-8", forHTTPHeaderField: "Content-Type")
        }
        return request
    }

    static func failure(_ status: Int, _ data: Data) -> GatewayError {
        let detail = (try? JSONDecoder().decode(ErrorBody.self, from: data))?.error
        return GatewayError(status: status, code: detail?.code ?? "http_\(status)", message: detail?.message ?? "")
    }

    func send(_ request: URLRequest) async throws -> Data {
        let (data, response) = try await Gateway.session.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard data.count <= Gateway.limit else { throw GatewayError(status: status, code: "too_large", message: "The answer was too large.") }
        guard (200..<300).contains(status) else { throw Gateway.failure(status, data) }
        return data
    }

    public func get<Answer: Decodable>(_ path: String, _ query: [String: String] = [:]) async throws -> Answer {
        try JSONDecoder().decode(Answer.self, from: try await send(request("GET", path, query, nil)))
    }
    public func send<Body: Encodable, Answer: Decodable>(_ method: String, _ path: String, _ body: Body) async throws -> Answer {
        try JSONDecoder().decode(Answer.self, from: try await send(request(method, path, [:], JSONEncoder().encode(body))))
    }
    public func delete(_ path: String) async throws { _ = try await send(request("DELETE", path, [:], nil)) }

    /// One task's events after `after`, as they happen. The stream ends when the connection does.
    public func events(task: String, after: Int) -> AsyncThrowingStream<TaskEvent, Error> {
        AsyncThrowingStream { continuation in
            let work = Task {
                do {
                    var ask = try request("GET", "/events/stream", ["after": String(after), "task_id": task], nil)
                    ask.setValue("text/event-stream", forHTTPHeaderField: "Accept")
                    let (bytes, response) = try await Gateway.session.bytes(for: ask)
                    let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                    guard status == 200 else { throw GatewayError(status: status, code: "http_\(status)", message: "") }
                    for try await line in bytes.lines { if let event = TaskEvent(streamLine: line) { continuation.yield(event) } }
                    continuation.finish()
                } catch { continuation.finish(throwing: error) }
            }
            continuation.onTermination = { _ in work.cancel() }
        }
    }
}

extension TaskEvent {
    /// The gateway writes each event as one `data:` line, so a line is enough; everything else (ready, keepalive) is nil.
    public init?(streamLine: String) {
        guard streamLine.hasPrefix("data:"),
              let event = try? JSONDecoder().decode(TaskEvent.self, from: Data(streamLine.dropFirst(5).utf8)) else { return nil }
        self = event
    }
}
