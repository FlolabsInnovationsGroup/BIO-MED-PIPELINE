import Foundation
import HealthKit

/// Reads Apple Health (Apple Watch and every other app that writes there) and hands the samples to the uploader.
/// Read only: it never writes to Apple Health.
public final class HealthBridge {
    public static let page = 2000
    private let store = HKHealthStore()
    private let uploader: Uploader
    private let history: Date
    private var running: Set<String> = []
    private let gate = NSLock()

    /// `history`: how far back the first reading goes.
    public init(uploader: Uploader, history: Date) {
        self.uploader = uploader
        self.history = history
    }

    /// Type, unit to read in, and the name of that unit on the wire. Oxygen and body fat come as 0 to 1 and are sent as "fraction".
    private static let quantities: [(HKQuantityTypeIdentifier, HKUnit, String)] = [
        (.heartRate, HKUnit.count().unitDivided(by: .minute()), "count/min"),
        (.restingHeartRate, HKUnit.count().unitDivided(by: .minute()), "count/min"),
        (.heartRateVariabilitySDNN, .secondUnit(with: .milli), "ms"),
        (.respiratoryRate, HKUnit.count().unitDivided(by: .minute()), "count/min"),
        (.oxygenSaturation, .percent(), "fraction"),
        (.bodyMass, .gramUnit(with: .kilo), "kg"),
        (.bodyFatPercentage, .percent(), "fraction"),
        (.stepCount, .count(), "count"),
        (.activeEnergyBurned, .kilocalorie(), "kcal"),
        (.dietaryWater, .literUnit(with: .milli), "mL")
    ]

    private var types: [HKSampleType] {
        Self.quantities.map { HKQuantityType($0.0) } + [HKCategoryType(.sleepAnalysis), HKObjectType.workoutType()]
    }

    /// Apple never tells an app that reading was refused: it looks the same as "no data". The app must say so to the athlete.
    public func askPermission() async throws {
        let workoutParts: Set<HKObjectType> = [HKQuantityType(.distanceWalkingRunning), HKQuantityType(.distanceCycling), HKQuantityType(.distanceSwimming)]
        try await store.requestAuthorization(toShare: [], read: Set(types as [HKObjectType]).union(workoutParts))
    }

    /// Call at every launch, also when iOS starts the app in the background: Apple requires the observers to exist by then.
    public func start() {
        for type in types {
            store.execute(HKObserverQuery(sampleType: type, predicate: nil) { [weak self] _, done, error in
                guard let self, error == nil else { done(); return }
                Task {
                    try? await self.sync(type)
                    try? await self.uploader.send()
                    done()          // without this call iOS stops the deliveries
                }
            })
            store.enableBackgroundDelivery(for: type, frequency: .hourly) { _, _ in }
        }
    }

    public func syncAll() async throws {
        for type in types { try await sync(type) }
        try await uploader.send()
    }

    /// Everything since the last anchor, also deletions. The anchor moves only after the page is on disk.
    public func sync(_ type: HKSampleType) async throws {
        guard enter(type.identifier) else { return }
        defer { leave(type.identifier) }
        while true {
            let old = anchor(type)
            let query = HKAnchoredObjectQueryDescriptor(
                predicates: [.sample(type: type, predicate: HKQuery.predicateForSamples(withStart: history, end: nil))],
                anchor: old, limit: Self.page)
            let r = try await query.result(for: store)
            let samples = r.addedSamples.compactMap(Self.wire)
            let gone = r.deletedObjects.map { $0.uuid.uuidString }
            if !samples.isEmpty || !gone.isEmpty {
                var batch = PhoneBatch(connector: "applehealth")
                batch.samples = samples
                batch.deleted = gone
                try await uploader.add(batch)
            }
            save(r.newAnchor, type)
            if r.addedSamples.count + r.deletedObjects.count < Self.page { return }
        }
    }

    /// Read everything again, for example after the athlete allowed one more kind of data on their page.
    public func forgetAnchors() {
        for t in types { UserDefaults.standard.removeObject(forKey: "atlas-anchor-\(t.identifier)") }
    }

    // MARK: one sample

    static func wire(_ s: HKSample) -> PhoneSample? {
        // The zone the sample was made in, only when Apple Health kept it. The phone's own zone would be a guess.
        let zone = (s.metadata?[HKMetadataKeyTimeZone] as? String).flatMap(TimeZone.init(identifier:))
        var out = PhoneSample(uuid: s.uuid.uuidString, type: s.sampleType.identifier, start: Clock.text(s.startDate), end: Clock.text(s.endDate),
                              utc_offset_min: zone.map { Clock.offset(s.startDate, $0) }, device: device(s), source: s.sourceRevision.source.name)
        switch s {
        case let q as HKQuantitySample:
            guard let (_, unit, name) = quantities.first(where: { $0.0.rawValue == q.quantityType.identifier }) else { return nil }
            out.value = q.quantity.doubleValue(for: unit)
            out.unit = name
        case let w as HKWorkout:
            out.type = "HKWorkoutType"
            out.value = w.duration
            out.unit = "s"
            out.label = String(describing: w.workoutActivityType.rawValue)
            let far = [HKQuantityTypeIdentifier.distanceWalkingRunning, .distanceCycling, .distanceSwimming]
                .compactMap { w.statistics(for: HKQuantityType($0))?.sumQuantity()?.doubleValue(for: .meter()) }
            out.distance_m = far.first
            out.energy_kcal = w.statistics(for: HKQuantityType(.activeEnergyBurned))?.sumQuantity()?.doubleValue(for: .kilocalorie())
        case let c as HKCategorySample:
            guard let stage = HKCategoryValueSleepAnalysis(rawValue: c.value) else { return nil }
            switch stage {
            case .inBed: out.category = "inBed"
            case .awake: out.category = "awake"
            case .asleepCore: out.category = "asleepCore"
            case .asleepDeep: out.category = "asleepDeep"
            case .asleepREM: out.category = "asleepREM"
            case .asleepUnspecified: out.category = "asleepUnspecified"
            @unknown default: return nil
            }
        default: return nil
        }
        return out
    }

    private static func device(_ s: HKSample) -> PhoneDevice? {
        guard let d = s.device else { return nil }
        return PhoneDevice(name: d.name ?? d.model ?? "Unnamed device", id: d.localIdentifier, manufacturer: d.manufacturer, model: d.model, hardware: d.hardwareVersion)
    }

    // MARK: anchors

    private func anchor(_ t: HKSampleType) -> HKQueryAnchor? {
        UserDefaults.standard.data(forKey: "atlas-anchor-\(t.identifier)").flatMap { try? NSKeyedUnarchiver.unarchivedObject(ofClass: HKQueryAnchor.self, from: $0) }
    }

    private func save(_ a: HKQueryAnchor, _ t: HKSampleType) {
        if let d = try? NSKeyedArchiver.archivedData(withRootObject: a, requiringSecureCoding: true) { UserDefaults.standard.set(d, forKey: "atlas-anchor-\(t.identifier)") }
    }

    private func enter(_ id: String) -> Bool { gate.withLock { running.insert(id).inserted } }
    private func leave(_ id: String) { _ = gate.withLock { running.remove(id) } }
}
