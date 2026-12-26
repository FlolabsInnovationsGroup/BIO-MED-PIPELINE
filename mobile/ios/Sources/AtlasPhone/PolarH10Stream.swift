import CoreBluetooth
import Foundation
import PolarBleSdk

/// Records ECG (130 Hz, microvolt), beat-to-beat intervals and heart rate from a Polar H10 and sends them in pieces.
/// Nothing is filled in: when the strap loses contact with the phone, the time of the next piece shows the gap.
@MainActor
public final class PolarH10Stream: NSObject, ObservableObject {
    @Published public private(set) var state = "Not connected"
    @Published public private(set) var heartRate: Int?

    private let uploader: Uploader
    private let api: PolarBleApi
    private var strap: PhoneDevice?
    private var recording: PhoneRecording?
    private var began = Date()
    private var tasks: [Task<Void, Never>] = []
    private var buffers: [String: (start: Double?, values: [Double])] = [:]
    private var sent: [String: Int] = [:]
    /// Sensor time (ns) that belongs to `anchorMs` after the start of the recording.
    private var anchor: (sensor: UInt64, ms: Double)?
    private var lastSensor: UInt64 = 0
    private var ticker: Task<Void, Never>?

    public init(uploader: Uploader) {
        self.uploader = uploader
        api = PolarBleApiDefaultImpl.polarImplementation(DispatchQueue.main, features: [.feature_hr, .feature_polar_online_streaming, .feature_device_info])
        super.init()
        api.observer = self
        api.deviceFeaturesObserver = self
    }

    /// `deviceId` is the code printed on the strap. Always name it: the nearest strap can belong to someone else.
    public func begin(deviceId: String) throws {
        guard recording == nil else { return }
        began = Date()
        buffers = [:]; sent = [:]; anchor = nil; lastSensor = 0
        strap = PhoneDevice(name: "Polar H10 \(deviceId)", id: deviceId, manufacturer: "Polar", model: "H10")
        recording = PhoneRecording(recording_id: UUID().uuidString, start: Clock.text(began), utc_offset_min: Clock.offset(began), ecg_hz: 130)
        state = "Connecting"
        try api.connectToDevice(deviceId)
        ticker = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 5_000_000_000)
                await self?.flush()
            }
        }
    }

    public func end() async {
        guard let id = strap?.id, recording != nil else { return }
        stopStreams()
        ticker?.cancel()
        try? api.disconnectFromDevice(id)
        await flush(close: true)
        recording = nil
        state = "Saved"
    }

    private func stopStreams() {
        tasks.forEach { $0.cancel() }
        tasks = []
    }

    private func streamHeartRate(_ id: String) {
        tasks.append(Task { [weak self] in
            guard let self else { return }
            do {
                for try await data in self.api.startHrStreaming(id) {
                    for s in data {
                        // The strap gives no time with a heart rate, so the phone's clock is used. Beats keep only their order.
                        // Without skin contact the strap reports 0: that is "no value", not a heart rate.
                        if s.hr > 0 {
                            self.heartRate = Int(s.hr)
                            await self.put("hr", at: Date().timeIntervalSince(self.began) * 1000, [Double(s.hr)], alone: true)
                        }
                        if !s.rrsMs.isEmpty { await self.put("rr", at: nil, s.rrsMs.map(Double.init)) }
                    }
                }
            } catch { self.state = "Heart rate stopped: \(error.localizedDescription)" }
        })
    }

    private func streamECG(_ id: String) {
        tasks.append(Task { [weak self] in
            guard let self else { return }
            do {
                let settings = try await self.api.requestStreamSettings(id, feature: .ecg).maxSettings()
                for try await data in self.api.startEcgStreaming(id, settings: settings) {
                    guard let first = data.first, let last = data.last else { continue }
                    if self.anchor == nil || first.timeStamp < self.lastSensor {
                        // First packet, or the strap restarted its clock: place it by its arrival on the phone.
                        await self.flush()
                        let arrived = Date().timeIntervalSince(self.began) * 1000
                        self.anchor = (first.timeStamp, max(0, arrived - Double(last.timeStamp - first.timeStamp) / 1e6))
                    }
                    guard let a = self.anchor else { continue }
                    self.lastSensor = last.timeStamp
                    await self.put("ecg", at: a.ms + Double(first.timeStamp - a.sensor) / 1e6, data.map { Double($0.voltage) })
                }
            } catch { self.state = "ECG stopped: \(error.localizedDescription)" }
        })
    }

    /// Joins packets into one piece only when they follow each other. After a break a new piece starts, with its own time.
    private func put(_ signal: String, at ms: Double?, _ values: [Double], alone: Bool = false) async {
        if let old = buffers[signal], !old.values.isEmpty {
            let expected = old.start.map { $0 + Double(old.values.count) * 1000 / 130 }
            let broken = signal == "ecg" && abs((ms ?? 0) - (expected ?? 0)) > 50
            if alone || broken || old.values.count + values.count > 2000 { await flush(only: signal) }
        }
        if buffers[signal]?.values.isEmpty ?? true { buffers[signal] = (ms, []) }
        buffers[signal]?.values += values
    }

    private var ready: [PhonePiece] = []

    private func flush(only: String? = nil, close: Bool = false) async {
        guard let rec = recording else { return }
        for (signal, b) in buffers where !b.values.isEmpty && (only == nil || only == signal) {
            ready.append(PhonePiece(recording_id: rec.recording_id, signal: signal, seq: sent[signal, default: 0], start_ms: b.start, values: b.values))
            sent[signal, default: 0] += 1
            buffers[signal] = nil
        }
        if only != nil && ready.count < 100 { return }
        guard !ready.isEmpty || (close && !sent.isEmpty) else { return }
        let pieces = ready
        ready = []
        var batch = PhoneBatch(connector: "polar_h10")
        batch.device = strap
        batch.recording = rec
        batch.pieces = pieces
        batch.close = close ? sent : nil
        do { try await uploader.add(batch) } catch {
            ready = pieces + ready          // the phone could not write it: keep it and try again
            state = "The phone could not save the recording: \(error.localizedDescription)"
            return
        }
        try? await uploader.send()
    }
}

extension PolarH10Stream: PolarBleApiObserver, PolarBleApiDeviceFeaturesObserver {
    nonisolated public func deviceConnecting(_ info: PolarDeviceInfo) {}

    nonisolated public func deviceConnected(_ info: PolarDeviceInfo) {
        Task { @MainActor in self.state = "Connected" }
    }

    nonisolated public func deviceDisconnected(_ info: PolarDeviceInfo, pairingError: Bool) {
        Task { @MainActor in
            self.stopStreams()
            self.heartRate = nil
            if self.recording != nil { self.state = "Connection lost, waiting for the strap" }
        }
    }

    nonisolated public func bleSdkFeatureReady(_ identifier: String, feature: PolarBleSdkFeature) {
        Task { @MainActor in
            guard self.recording != nil else { return }
            if feature == .feature_hr { self.streamHeartRate(identifier) }
            if feature == .feature_polar_online_streaming { self.streamECG(identifier) }
        }
    }
}
