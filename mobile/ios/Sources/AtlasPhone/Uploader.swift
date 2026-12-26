import Foundation
import Security

public enum UploadError: Error { case notPaired, pairing(String), badServer }

/// Keeps every batch on disk until the server has stored it, then sends them in order.
/// Sending twice is safe: the server knows samples by their id and pieces by their number.
public actor Uploader {
    private let base: URL
    private let waiting: URL
    private let refused: URL
    private var sending = false
    private var count = 0

    /// `base` is the address of the Atlas, for example https://atlas.example.org . Only https is accepted.
    public init(base: URL) throws {
        guard base.scheme == "https" else { throw UploadError.badServer }
        self.base = base
        let root = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
        waiting = root.appendingPathComponent("atlas-waiting", isDirectory: true)
        refused = root.appendingPathComponent("atlas-refused", isDirectory: true)
        for var folder in [waiting, refused] {
            // Readable after the first unlock, so that a background delivery can write while the phone is locked.
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                    attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
            var v = URLResourceValues()
            v.isExcludedFromBackup = true
            try folder.setResourceValues(v)
        }
    }

    // MARK: pairing

    /// The athlete makes the code on their own page ("My wearable data"). The key that comes back stays in the Keychain.
    public func pair(code: String, label: String) async throws {
        struct Reply: Decodable { var key: String }
        var r = request("pair")
        r.httpBody = try JSONEncoder().encode(["code": code, "label": label])
        let (data, response) = try await URLSession.shared.data(for: r)
        guard (response as? HTTPURLResponse)?.statusCode == 201 else {
            throw UploadError.pairing("The code was not accepted. Make a new one on your page.")
        }
        try KeyStore.save(try JSONDecoder().decode(Reply.self, from: data).key)
    }

    /// Forgets this phone on the server, then deletes the key and everything that still waits here.
    public func unpair() async throws {
        if let key = KeyStore.read() {
            var r = URLRequest(url: base.appendingPathComponent("api/v3/connectors/phone"))
            r.httpMethod = "DELETE"
            r.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
            let (_, response) = try await URLSession.shared.data(for: r)
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            guard (200..<300).contains(status) || status == 401 else { throw UploadError.badServer }
        }
        KeyStore.delete()
        for folder in [waiting, refused] {
            for f in try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil) { try FileManager.default.removeItem(at: f) }
        }
    }

    // MARK: queue

    /// Returns only after the batch is safely on disk.
    public func add(_ batch: PhoneBatch) throws {
        count += 1
        let name = String(format: "%015.0f-%06d.json", Date().timeIntervalSince1970 * 1000, count)
        try JSONEncoder().encode(batch).write(to: waiting.appendingPathComponent(name),
                                              options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    /// Sends what waits. Stops at the first network or server problem and keeps the rest for the next call.
    public func send() async throws {
        guard !sending else { return }
        guard let key = KeyStore.read() else { throw UploadError.notPaired }
        sending = true
        defer { sending = false }
        let files = try FileManager.default.contentsOfDirectory(at: waiting, includingPropertiesForKeys: nil)
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
        for f in files {
            var r = request("batches")
            r.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
            r.httpBody = try Data(contentsOf: f)
            let (_, response) = try await URLSession.shared.data(for: r)
            switch (response as? HTTPURLResponse)?.statusCode ?? 0 {
            case 200..<300: try FileManager.default.removeItem(at: f)
            case 401: throw UploadError.notPaired
            case 409, 413, 422: try FileManager.default.moveItem(at: f, to: refused.appendingPathComponent(f.lastPathComponent))   // kept for a look, never dropped silently
            default: throw UploadError.badServer
            }
        }
    }

    public func counts() -> (waiting: Int, refused: Int) {
        func n(_ u: URL) -> Int { (try? FileManager.default.contentsOfDirectory(atPath: u.path).count) ?? 0 }
        return (n(waiting), n(refused))
    }

    private func request(_ what: String) -> URLRequest {
        var r = URLRequest(url: base.appendingPathComponent("api/v3/connectors/phone/\(what)"))
        r.httpMethod = "POST"
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        return r
    }
}

enum KeyStore {
    private static let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "atlas-phone-key",
                                               kSecAttrAccount as String: "key"]

    static func save(_ key: String) throws {
        delete()
        var q = query
        q[kSecValueData as String] = Data(key.utf8)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(q as CFDictionary, nil)
        guard status == errSecSuccess else { throw NSError(domain: NSOSStatusErrorDomain, code: Int(status)) }
    }

    static func read() -> String? {
        var q = query
        q[kSecReturnData as String] = true
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }

    static func delete() { SecItemDelete(query as CFDictionary) }
}
