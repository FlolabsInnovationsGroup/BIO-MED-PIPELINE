import Foundation

// The message of POST /api/v3/connectors/phone/batches. The server refuses unknown fields, so these names must match
// backend/atlas/connectors/phone.py exactly.

public struct PhoneDevice: Codable, Sendable {
    public var name: String
    public var id: String?
    public var manufacturer: String?
    public var model: String?
    public var hardware: String?
}

public struct PhoneSample: Codable, Sendable {
    public var uuid: String
    public var type: String
    public var value: Double?
    public var unit: String?
    public var category: String?
    public var start: String
    public var end: String
    public var utc_offset_min: Int?
    public var device: PhoneDevice?
    public var source: String?
    public var label: String?
    public var distance_m: Double?
    public var energy_kcal: Double?
}

public struct PhonePiece: Codable, Sendable {
    public var recording_id: String
    public var signal: String
    public var seq: Int
    public var start_ms: Double?
    public var values: [Double]
}

public struct PhoneRecording: Codable, Sendable {
    public var recording_id: String
    public var start: String
    public var utc_offset_min: Int?
    public var ecg_hz: Double?
}

public struct PhoneBatch: Codable, Sendable {
    public var connector: String
    public var batch_id = UUID().uuidString
    public var device: PhoneDevice?
    public var samples: [PhoneSample] = []
    public var deleted: [String] = []
    public var recording: PhoneRecording?
    public var pieces: [PhonePiece] = []
    public var close: [String: Int]?
}

enum Clock {
    static func text(_ d: Date) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.string(from: d)
    }

    static func offset(_ d: Date, _ zone: TimeZone = .current) -> Int { zone.secondsFromGMT(for: d) / 60 }
}
