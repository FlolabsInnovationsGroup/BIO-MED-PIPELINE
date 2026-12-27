# Atlas phone app (iOS), first source draft

**Status: in development. This code was never compiled, run or tested on a device.** It was written on a computer
without Xcode. Only its syntax was checked, and the server side was tested with SYNTHETIC messages
(`neurobuddy-coach/tests/atlas/test_wearables.py`).

| Part | What it does |
|---|---|
| `Sources/AtlasPhone/Wire.swift` | The message format of `POST /api/v3/connectors/phone/batches` |
| `Sources/AtlasPhone/Uploader.swift` | Pairing by code, key in the Keychain, queue on disk, safe repeats |
| `Sources/AtlasPhone/HealthBridge.swift` | Apple Health: anchored queries, deletions, background delivery. Read only |
| `Sources/AtlasPhone/PolarH10Stream.swift` | Polar H10: ECG 130 Hz, beat intervals, heart rate, sent every 5 seconds |
| `App/AtlasPhoneApp.swift` | A minimal screen to pair, connect and record |

## What is needed to build it
1. A Mac with Xcode, an Apple developer account, an iPhone, an Apple Watch and a Polar H10.
2. A new iOS app target (iOS 16 or later) with `App/AtlasPhoneApp.swift` and this folder as a local package.
3. Capabilities: HealthKit with Background Delivery; Background Modes > Uses Bluetooth LE accessories.
4. Info.plist: `NSHealthShareUsageDescription`, `NSBluetoothAlwaysUsageDescription`, and `AtlasBaseURL` (the https address).

## Known limits
- Apple does not say when reading was refused. It looks the same as "no data".
- iOS decides when background delivery happens. It cannot be proven in the simulator.
- iPhone and Watch can both count the same steps. Samples are kept apart by device and must not be added together.
- Workout types arrive as Apple's number, not as a name. Watch ECG files, beat series and GPS routes are not read yet.
- The H10 heart rate has no sensor time, so the phone's clock is used. ECG spacing follows the strap's own clock; its start is
  placed by arrival on the phone, so expect an offset of up to a few hundred milliseconds against other devices.
- No athlete may use it with real data before login, permissions and data isolation are validated.

Sources: [Polar BLE SDK](https://github.com/polarofficial/polar-ble-sdk),
[HKObserverQuery](https://developer.apple.com/documentation/healthkit/hkobserverquery),
[background delivery](https://developer.apple.com/documentation/healthkit/hkhealthstore/enablebackgrounddelivery(for:frequency:withcompletion:)).
