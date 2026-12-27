import Foundation
import Observation
import Security
import UIKit

struct Computer: Codable, Identifiable, Hashable { let id: String, name: String, url: String }

/// Tokens live in the Keychain of this device only; they are not part of any backup to another device.
enum Vault {
    private static func query(_ id: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "chintu.gateway", kSecAttrAccount as String: id]
    }
    static func save(_ token: String, for id: String) -> Bool {
        SecItemDelete(query(id) as CFDictionary)
        var item = query(id)
        item[kSecValueData as String] = Data(token.utf8)
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }
    static func token(for id: String) -> String? {
        var item = query(id), found: AnyObject?
        item[kSecReturnData as String] = true
        guard SecItemCopyMatching(item as CFDictionary, &found) == errSecSuccess, let data = found as? Data else { return nil }
        return String(decoding: data, as: UTF8.self)
    }
    static func remove(_ id: String) { SecItemDelete(query(id) as CFDictionary) }
}

@MainActor @Observable
final class AppModel {
    private(set) var computers: [Computer]
    private(set) var computer: Computer?
    private(set) var projects: [Project] = []
    private(set) var providers: [Provider] = []
    private(set) var chats: [Conversation] = []
    private(set) var boardOn = false
    private(set) var pending = 0
    private(set) var loading = false
    var problem: String?

    init() {
        let saved = UserDefaults.standard.data(forKey: "computers").flatMap { try? JSONDecoder().decode([Computer].self, from: $0) } ?? []
        computers = saved
        let last = UserDefaults.standard.string(forKey: "computer")
        computer = saved.first { $0.id == last } ?? saved.first
    }

    var gateway: Gateway? { computer.flatMap { try? Gateway(base: $0.url, token: Vault.token(for: $0.id)) } }

    private func keep() {
        UserDefaults.standard.set(try? JSONEncoder().encode(computers), forKey: "computers")
        UserDefaults.standard.set(computer?.id, forKey: "computer")
    }

    /// Words for the owner; an error from the network layer is turned into what to check.
    func explain(_ error: Error) -> String {
        if let known = error as? GatewayError {
            return known.status == 401 ? "This device is no longer paired with the computer. Pair it again." : known.localizedDescription
        }
        if error is DecodingError { return "The computer runs a version of Chintu this app does not understand. Update both." }
        return "Couldn't reach \(computer?.name ?? "the computer"). Check that Tailscale is on here and the computer is awake."
    }
    func show(_ error: Error) {
        if error is CancellationError || (error as? URLError)?.code == .cancelled { return }
        problem = explain(error)
    }

    func pair(_ text: String) async -> Bool {
        do {
            let code = try PairingCode(text)
            let known = computers.first { $0.url == code.url }
            let answer: PairResponse = try await Gateway(base: code.url, token: nil).send("POST", "/pair", PairRequest(
                enrollment_secret: code.secret, client_name: UIDevice.current.name, previous_token: known.flatMap { Vault.token(for: $0.id) }))
            let added = Computer(id: answer.client_id, name: code.name, url: code.url)
            guard Vault.save(answer.token, for: added.id) else { problem = "The Keychain did not save the pairing."; return false }
            if let known, known.id != added.id { Vault.remove(known.id) }
            computers = computers.filter { $0.url != code.url } + [added]
            select(added)
            return true
        } catch {
            problem = (error as? GatewayError).map { $0.localizedDescription } ?? "Couldn't reach that computer. Check that Tailscale is on here."
            return false
        }
    }

    func select(_ next: Computer) {
        computer = next; projects = []; providers = []; chats = []; boardOn = false; pending = 0
        keep()
    }

    func forget(_ gone: Computer) async {
        // The computer should stop trusting this device; when it is away, the owner revokes it there.
        do { try await Gateway(base: gone.url, token: Vault.token(for: gone.id)).delete("/clients/me") } catch {
            problem = "\(gone.name) could not be told. Remove this device there under Paired devices."
        }
        Vault.remove(gone.id)
        computers.removeAll { $0.id == gone.id }
        if computer?.id == gone.id { computer = nil; if let next = computers.first { select(next) } }
        keep()
    }

    func refresh() async {
        guard let gateway, let asked = computer else { return }
        loading = true
        defer { loading = false }
        do {
            async let info: Info = gateway.get("/info")
            async let projects: Projects = gateway.get("/projects")
            async let agents: Capabilities = gateway.get("/capabilities")
            async let chats: ConversationsPage = gateway.get("/conversations", ["limit": "50"])
            let found = try await (info, projects, agents, chats)
            guard computer == asked else { return }
            boardOn = found.0.features?.contains("board") ?? false
            self.projects = found.1.projects
            providers = found.2.providers.filter(\.available)
            self.chats = found.3.conversations.sorted { $0.updated_at > $1.updated_at }
            if boardOn {
                let page: DecisionsPage = try await gateway.get("/decisions", ["limit": "1"])
                if computer == asked { pending = page.pending }
            }
        } catch { if computer == asked { show(error) } }
    }

    func answer(_ decision: Decision, _ yes: Bool, note: String? = nil) async -> Bool {
        guard let gateway else { return false }
        do {
            let _: Decision = try await gateway.send("POST", "/decisions/\(decision.id)/answer", DecisionAnswer(
                answer: yes ? "approve" : "deny", unlocked: UIApplication.shared.isProtectedDataAvailable, note: note))
            pending = max(0, pending - 1)
            return true
        } catch { show(error); return false }
    }
}
