import CoreBluetooth
import TremorCore

/// One packet as it arrived, on the clock of the session.
struct Packet {
    var device: UUID
    var bytes: [UInt8]
    var ns: Int64
}

struct Device: Identifiable, Equatable {
    enum State: Equatable {
        case found, connecting, connected
        case failed(String)
    }
    var id: UUID
    var name: String
    var rssi: Int
    var state = State.found
}

/// Finds and connects WitMotion Bluetooth sensors. Everything runs on its own queue, so arrival
/// times do not depend on how busy the screen is.
final class BluetoothLink: NSObject {
    struct Status: Equatable {
        var problem: String?
        var scanning = false
        var devices: [Device] = []
    }
    /// Called on the main queue after a change.
    var onStatus: ((Status) -> Void)?

    private let queue = DispatchQueue(label: "tremorlab.bluetooth", qos: .userInteractive)
    private var central: CBCentralManager?
    private var status = Status()
    private var peripherals: [UUID: CBPeripheral] = [:]
    private var commands: [UUID: CBCharacteristic] = [:]
    /// Sensors to keep connected. A lost one is connected again when it comes back.
    private var wanted: Set<UUID> = []
    private var showAll = false

    private let lock = NSLock()
    private var inbox: [Packet] = []

    private static let service = CBUUID(string: WitBLE.service)
    private static let notify = CBUUID(string: WitBLE.notify)
    private static let write = CBUUID(string: WitBLE.write)

    func drain() -> [Packet] {
        lock.lock()
        defer { lock.unlock() }
        let out = inbox
        inbox.removeAll(keepingCapacity: true)
        return out
    }

    /// The first call makes iPadOS ask for permission.
    func scan(showAll: Bool) {
        queue.async { [self] in
            self.showAll = showAll
            status.scanning = true
            status.devices.removeAll { $0.state == .found || !isOffered($0.name) && !wanted.contains($0.id) }
            if central == nil {
                central = CBCentralManager(delegate: self, queue: queue)
                queue.asyncAfter(deadline: .now() + 60) { [weak self] in self?.pollBattery() }
            } else {
                startScan()
            }
            publish()
        }
    }

    func stopScan() {
        queue.async { [self] in
            status.scanning = false
            central?.stopScan()
            publish()
        }
    }

    func connect(_ id: UUID) {
        queue.async { [self] in
            guard let p = peripherals[id], let central, central.state == .poweredOn else { return }
            wanted.insert(id)
            set(id, .connecting)
            central.connect(p)
        }
    }

    func disconnect(_ id: UUID) {
        queue.async { [self] in drop(id) }
    }

    func disconnectAll() {
        queue.async { [self] in wanted.forEach(drop) }
    }

    // MARK: on the queue

    private func drop(_ id: UUID) {
        wanted.remove(id)
        commands[id] = nil
        if let p = peripherals[id] { central?.cancelPeripheralConnection(p) }
        set(id, .found)
    }

    private func isOffered(_ name: String) -> Bool { showAll || name.uppercased().hasPrefix("WT") }

    private func startScan() {
        guard let central, central.state == .poweredOn, status.scanning else { return }
        // the sensors do not all announce their service, so the name decides
        central.scanForPeripherals(withServices: nil)
    }

    private func set(_ id: UUID, _ s: Device.State) {
        guard let i = status.devices.firstIndex(where: { $0.id == id }) else { return }
        status.devices[i].state = s
        publish()
    }

    private func publish() {
        let s = status
        DispatchQueue.main.async { self.onStatus?(s) }
    }

    private func send(_ bytes: [UInt8], to p: CBPeripheral, after delay: Double = 0) {
        queue.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let c = self?.commands[p.identifier], p.state == .connected else { return }
            p.writeValue(
                Data(bytes), for: c,
                type: c.properties.contains(.writeWithoutResponse) ? .withoutResponse : .withResponse)
        }
    }

    private func pollBattery() {
        for id in commands.keys { peripherals[id].map { send(WitBLE.readBattery, to: $0) } }
        queue.asyncAfter(deadline: .now() + 60) { [weak self] in self?.pollBattery() }
    }
}

extension BluetoothLink: CBCentralManagerDelegate {
    func centralManagerDidUpdateState(_ c: CBCentralManager) {
        switch c.state {
        case .poweredOn: status.problem = nil
        case .poweredOff: status.problem = "Bluetooth is off. Switch it on in Settings."
        case .unauthorized:
            status.problem = "TremorLab may not use Bluetooth. Allow it in Settings > Apps > TremorLab."
        case .unsupported: status.problem = "This device has no Bluetooth LE. The simulator still works."
        default: status.problem = nil
        }
        commands = [:]
        for i in status.devices.indices {
            let id = status.devices[i].id
            status.devices[i].state = wanted.contains(id) ? .connecting : .found
            if c.state == .poweredOn, wanted.contains(id), let p = peripherals[id] { c.connect(p) }
        }
        publish()
        startScan()
    }

    func centralManager(
        _ c: CBCentralManager, didDiscover p: CBPeripheral, advertisementData ad: [String: Any],
        rssi: NSNumber
    ) {
        let name = ad[CBAdvertisementDataLocalNameKey] as? String ?? p.name ?? ""
        guard !name.isEmpty, isOffered(name) else { return }
        peripherals[p.identifier] = p
        p.delegate = self
        if let i = status.devices.firstIndex(where: { $0.id == p.identifier }) {
            status.devices[i].rssi = rssi.intValue
        } else {
            status.devices.append(Device(id: p.identifier, name: name, rssi: rssi.intValue))
        }
        publish()
    }

    func centralManager(_ c: CBCentralManager, didConnect p: CBPeripheral) {
        p.discoverServices([Self.service])
    }

    func centralManager(_ c: CBCentralManager, didFailToConnect p: CBPeripheral, error: Error?) {
        fail(p, error?.localizedDescription ?? "Connection failed")
    }

    func centralManager(
        _ c: CBCentralManager, didDisconnectPeripheral p: CBPeripheral, error: Error?
    ) {
        commands[p.identifier] = nil
        guard wanted.contains(p.identifier) else { return }
        set(p.identifier, .connecting)
        c.connect(p)  // stays pending until the sensor is back
    }

    private func fail(_ p: CBPeripheral, _ why: String) {
        wanted.remove(p.identifier)
        central?.cancelPeripheralConnection(p)
        set(p.identifier, .failed(why))
    }
}

extension BluetoothLink: CBPeripheralDelegate {
    func peripheral(_ p: CBPeripheral, didDiscoverServices error: Error?) {
        guard let s = p.services?.first(where: { $0.uuid == Self.service }) else {
            return fail(p, "Not a WitMotion Bluetooth 5 sensor")
        }
        p.discoverCharacteristics([Self.notify, Self.write], for: s)
    }

    func peripheral(
        _ p: CBPeripheral, didDiscoverCharacteristicsFor s: CBService, error: Error?
    ) {
        let found = s.characteristics ?? []
        guard let data = found.first(where: { $0.uuid == Self.notify }),
            let command = found.first(where: { $0.uuid == Self.write })
        else { return fail(p, "The sensor offers no data channel") }
        commands[p.identifier] = command
        p.setNotifyValue(true, for: data)
    }

    func peripheral(
        _ p: CBPeripheral, didUpdateNotificationStateFor c: CBCharacteristic, error: Error?
    ) {
        if let error { return fail(p, error.localizedDescription) }
        guard c.isNotifying else { return }
        set(p.identifier, .connected)
        send(WitBLE.unlock, to: p)
        send(WitBLE.rate100Hz, to: p, after: 0.1)
        send(WitBLE.readBattery, to: p, after: 0.3)
    }

    func peripheral(_ p: CBPeripheral, didUpdateValueFor c: CBCharacteristic, error: Error?) {
        let ns = monotonicNs()
        guard c.uuid == Self.notify, let data = c.value else { return }
        lock.lock()
        inbox.append(Packet(device: p.identifier, bytes: [UInt8](data), ns: ns))
        lock.unlock()
    }
}
