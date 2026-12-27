import XCTest
@testable import ChintuCore

final class CoreTests: XCTestCase {
    /// The contract's own examples, so the app and the gateway cannot drift apart unnoticed.
    func example<T: Decodable>(_ name: String, _ type: T.Type) throws -> T {
        var root = URL(fileURLWithPath: #filePath)
        for _ in 0..<4 { root.deleteLastPathComponent() }
        return try JSONDecoder().decode(type, from: Data(contentsOf: root.appendingPathComponent("contracts/examples/\(name).json")))
    }

    func testReadsTheContractsExamples() throws {
        XCTAssertFalse(try example("cards-page", CardsPage.self).cards.isEmpty)
        XCTAssertFalse(try example("decisions-page", DecisionsPage.self).decisions.isEmpty)
        XCTAssertFalse(try example("event-page", EventsPage.self).events.isEmpty)
        XCTAssertFalse(try example("task-accepted", TaskAccepted.self).task.task_id.isEmpty)
        XCTAssertFalse(try example("conversation-created", ConversationCreated.self).conversation.id.isEmpty)
        XCTAssertFalse(try example("error", ErrorBody.self).error.code.isEmpty)
    }

    func testOnlyAPrivateTailscaleAddressIsAccepted() throws {
        XCTAssertEqual(try Gateway.checked(" https://Box.tail1.ts.net/ "), "https://box.tail1.ts.net")
        for bad in ["http://box.tail1.ts.net", "https://box.example.com", "https://ts.net.example.com", "https://a@box.tail1.ts.net",
                    "https://box.tail1.ts.net/x", "https://box.tail1.ts.net:8443", "https://box.tail1.ts.net?x=1", "box"] {
            XCTAssertThrowsError(try Gateway.checked(bad), bad)
        }
    }

    func testReadsAPairingCode() throws {
        let code = try PairingCode(#"{"chintu":1,"url":"https://box.tail1.ts.net","name":"Box","aliases":"","secret":"aaaabbbbaaaabbbb"}"#)
        XCTAssertEqual([code.url, code.name, code.secret], ["https://box.tail1.ts.net", "Box", "aaaabbbbaaaabbbb"])
        for bad in ["hello", #"{"chintu":2,"url":"https://box.tail1.ts.net","secret":"x"}"#, #"{"chintu":1,"url":"https://evil.example","secret":"x"}"#] {
            XCTAssertThrowsError(try PairingCode(bad), bad)
        }
    }

    func testRequestsCarryTheTokenInAHeaderOnlyAndEscapeTheQuery() throws {
        let ask = try Gateway(base: "https://box.tail1.ts.net", token: "secret").request("GET", "/directories", ["path": "a b+c&d"], nil)
        XCTAssertEqual(ask.url?.absoluteString, "https://box.tail1.ts.net/api/v1/directories?path=a%20b%2Bc%26d")
        XCTAssertEqual(ask.value(forHTTPHeaderField: "Authorization"), "Bearer secret")
        XCTAssertEqual(ask.value(forHTTPHeaderField: "X-Chintu-Protocol"), "1")
    }

    func event(_ id: Int, _ kind: String, _ text: String) -> TaskEvent {
        TaskEvent(streamLine: #"data: {"event_id":\#(id),"task_id":"t","kind":"\#(kind)","payload":{"text":"\#(text)"}}"#)!
    }

    func testAReplyGrowsAndSurvivesAReconnect() {
        var reply = LiveReply()
        reply.add(event(1, "progress", "Using: Read")); reply.add(event(2, "output_delta", "Hel")); reply.add(event(3, "output_delta", "lo"))
        XCTAssertEqual([reply.text, reply.step], ["Hello", "Using: Read"])
        reply.add(event(3, "output_delta", "lo"))
        reply.add(event(4, "output", "Hello."))
        reply.add(event(5, "output_delta", "More"))
        XCTAssertEqual(reply.text, "Hello.\n\nMore")
        reply.add(event(6, "completed", ""))
        XCTAssertTrue(reply.ended)
        XCTAssertNil(TaskEvent(streamLine: ": keepalive")); XCTAssertNil(TaskEvent(streamLine: "data: {}"))
    }

    func testFieldsGoOutAsTheyCameIn() throws {
        let raw = Data(#"{"a":"x","b":["y","z"]}"#.utf8)
        let fields = try JSONDecoder().decode([String: FieldValue].self, from: raw)
        XCTAssertEqual(fields, ["a": .text("x"), "b": .list(["y", "z"])])
        XCTAssertEqual(try JSONDecoder().decode([String: FieldValue].self, from: JSONEncoder().encode(fields)), fields)
    }

    func testUnsetValuesAreLeftOutOfAnUpdate() throws {
        let sent = String(decoding: try JSONEncoder().encode(CardUpdate(expected_version: 3, status: "done")), as: UTF8.self)
        XCTAssertFalse(sent.contains("assign_to_agent"))
    }

    func testDaysPausesAndStamps() {
        XCTAssertTrue(Cards.validDay("2026-12-27"))
        for bad in ["2026-02-30", "27-12-2026", "2026-1-1", ""] { XCTAssertFalse(Cards.validDay(bad), bad) }
        var pause = Pause(seconds: 1)
        XCTAssertFalse(pause.finished(at: 100))
        pause.hear("hello", at: 1); pause.hear("hello there", at: 1.5); pause.hear("hello there", at: 2.4)
        XCTAssertFalse(pause.finished(at: 2.4)); XCTAssertTrue(pause.finished(at: 2.5))
        XCTAssertNotNil(when("2026-12-26T14:40:40.512012Z")); XCTAssertNotNil(when("2026-12-26T14:40:40Z")); XCTAssertNil(when("soon"))
    }
}
