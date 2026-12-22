import Observation
import SwiftUI
import TremorCore

enum AppTab: String, CaseIterable {
    case sensors = "Sensors"
    case record = "Record"
    case intraop = "Intraop DBS"
    case sessions = "Sessions"
}

/// Connects sensors or simulator with the engine and tells the screens when to redraw.
/// Used on the main thread only.
@Observable
final class AppModel {
    var tab = AppTab.sensors
    /// Goes up when the session changes. Screens read it through `engine`.
    private(set) var revision = 0
    /// Redraw counters: traces 20 times, numbers twice a second.
    private(set) var frame = 0
    private(set) var slow = 0
    private(set) var bluetooth = BluetoothLink.Status()
    private(set) var scenario: Simulator.Scenario?
    private(set) var spectra: [Int: LiveSpectrum] = [:]
    /// Sessions whose report is being written
    private(set) var writing: Set<String> = []
    var message: String?
    var showGyro = true
    var selected = 1

    // the setup form, kept while the app runs
    var patient = ""
    var medication = "NA"
    var dbs = "NA"
    var dbsSettings = ""
    var notes = ""

    static let root = URL.documentsDirectory.appending(path: "sessions")

    @ObservationIgnored private let core: Engine
    @ObservationIgnored private let link = BluetoothLink()
    @ObservationIgnored private let time = SessionClock()
    @ObservationIgnored private var sim: Simulator?
    @ObservationIgnored private var simT0: Int64 = 0
    @ObservationIgnored private var simNs: Int64 = 0
    @ObservationIgnored private var timer: Timer?
    @ObservationIgnored private var seen = (-1, false)
    @ObservationIgnored private var seenError: String?
    /// Fixed number of every sensor this iPad has used, by its Bluetooth identifier
    private(set) var numbers: [String: Int]
    /// Body site by "template/number"
    private var chosenSites: [String: String]

    init() {
        let time = time
        core = Engine(root: Self.root, clock: { time.now })
        numbers = UserDefaults.standard.dictionary(forKey: "numbers") as? [String: Int] ?? [:]
        chosenSites = UserDefaults.standard.dictionary(forKey: "sites") as? [String: String] ?? [:]
        prepareFolder()
        link.onStatus = { [weak self] in self?.bluetooth = $0 }
        core.onStim = { [weak self] in self?.sim?.follow($0, $1) }
        let t = Timer(timeInterval: 0.05, repeats: true) { [weak self] _ in self?.pump() }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    /// Patient data stay out of iCloud backups; sharing is an explicit step.
    private func prepareFolder() {
        do {
            var root = Self.root
            try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
            var v = URLResourceValues()
            v.isExcludedFromBackup = true
            try root.setResourceValues(v)
        } catch { message = "The session folder cannot be used: \(error.localizedDescription)" }
    }

    var engine: Engine {
        _ = revision
        return core
    }

    // MARK: data

    private func pump() {
        drain()
        frame += 1
        if frame % 10 == 0 {
            spectra = Dictionary(
                uniqueKeysWithValues: core.sensors.keys.compactMap { n in
                    core.live(node: n, gyro: showGyro).map { (n, $0) }
                })
            slow += 1
        }
        changed()
    }

    /// Packets are handled at the time they arrived, also after a delay of the screen, so every
    /// sample is stored under the task that was running at that time.
    private func drain() {
        for p in link.drain() {
            guard sim == nil, let n = numbers[p.device.uuidString] else { continue }
            time.replay(p.ns)
            core.tick()
            core.ingest(node: n, p.bytes, ns: p.ns)
        }
        if let sim {
            let end = monotonicNs()
            let burst: Int64 = 30_000_000
            while simNs + burst <= end {
                simNs += burst
                time.replay(simNs)
                core.tick()
                for n in 1...sim.scenario.nodes {
                    for f in sim.frames(node: n, until: Double(simNs - simT0) / 1e9) {
                        core.ingest(node: n, f, ns: simNs)
                    }
                }
            }
        }
        time.live()
        core.tick()
    }

    private func changed() {
        let state = (core.runner?.events.count ?? 0, core.active)
        if state != seen {
            seen = state
            revision += 1
        }
        if core.recording?.error != seenError {
            seenError = core.recording?.error
            if let seenError { message = seenError }
        }
    }

    // MARK: sensors

    /// Numbers of the sensors in use, connected or simulated.
    var nodes: [Int] {
        if let scenario { return Array(1...scenario.nodes) }
        return bluetooth.devices.filter { $0.state == .connected || $0.state == .connecting }
            .compactMap { numbers[$0.id.uuidString] }.sorted()
    }

    func scan(showAll: Bool) { link.scan(showAll: showAll) }
    func stopScan() { link.stopScan() }

    func connect(_ d: Device) {
        guard !core.active else { return }
        endSimulation()
        if numbers[d.id.uuidString] == nil {
            let used = Set(numbers.values)
            numbers[d.id.uuidString] = (1...).first { !used.contains($0) }
            UserDefaults.standard.set(numbers, forKey: "numbers")
        }
        link.connect(d.id)
    }

    func disconnect(_ d: Device) {
        guard !core.active else { return }
        link.disconnect(d.id)
        drain()
        if let n = numbers[d.id.uuidString] { core.forget(node: n) }
    }

    /// Frees the numbers of sensors that are not connected, for a set that was replaced.
    func renumber() {
        guard !core.active else { return }
        let keep = Set(bluetooth.devices.filter { $0.state != .found }.map(\.id.uuidString))
        numbers = numbers.filter { keep.contains($0.key) }
        UserDefaults.standard.set(numbers, forKey: "numbers")
    }

    func simulate(_ s: Simulator.Scenario) {
        guard !core.active else { return }
        link.disconnectAll()
        core.forgetAll()
        sim = Simulator(s)
        simT0 = monotonicNs()
        simNs = simT0
        scenario = s
    }

    func endSimulation() {
        guard sim != nil, !core.active else { return }
        (sim, scenario) = (nil, nil)
        core.forgetAll()
    }

    // MARK: sites

    func site(_ node: Int, _ template: String) -> String {
        if let s = chosenSites["\(template)/\(node)"], scenario == nil { return s }
        let t = siteTemplates[template] ?? []
        return t.indices.contains(node - 1) ? t[node - 1] : unusedSite
    }

    func setSite(_ node: Int, _ template: String, _ site: String) {
        chosenSites["\(template)/\(node)"] = site
        UserDefaults.standard.set(chosenSites, forKey: "sites")
    }

    func siteMap(_ template: String) -> [String: String] {
        Dictionary(uniqueKeysWithValues: nodes.map { ("\($0)", site($0, template)) })
    }

    /// Why the session cannot start, or nil.
    func problem(_ template: String, side: Side? = nil, intraop: Bool = false) -> String? {
        if let p = Engine.problem(
            patient: patient, map: siteMap(template), side: side, intraop: intraop)
        {
            return p
        }
        let silent = nodes.filter {
            site($0, template) != unusedSite && (core.sensors[$0]?.rate(now: core.now) ?? 0) == 0
        }
        return silent.isEmpty
            ? nil : "No data from sensor \(silent.map(String.init).joined(separator: ", "))."
    }

    // MARK: sessions

    private func meta(_ template: String) -> SessionMeta {
        var m = SessionMeta(patient: patient, protocol: "")
        (m.medication, m.dbs, m.dbs_settings, m.notes) = (medication, dbs, dbsSettings, notes)
        m.sensor_map = siteMap(template)
        m.port = scenario.map { "sim:\($0.rawValue)" } ?? "bluetooth"
        return m
    }

    func start(_ spec: ProtocolSpec) {
        attempt { try core.start(spec, meta(spec.sensor_template)) }
    }

    func startIntraop(_ battery: ProtocolSpec, side: Side, target: String) {
        attempt { try core.startIntraop(battery, side: side, target: target, meta("intraop")) }
    }

    private func attempt(_ f: () throws -> Void) {
        drain()
        do { try f() } catch { message = "The session cannot start: \(error.localizedDescription)" }
        changed()
    }

    /// Every button of a session goes through here: first the data up to now, then the action.
    func act<R: ProtocolRunner>(_ type: R.Type, _ f: (R) -> Void) {
        drain()
        core.act(type, f)
        changed()
    }
    func intraop(_ f: (IntraopRunner) -> Void) { act(IntraopRunner.self, f) }

    func setRun(_ id: Int, rejected: Bool) {
        core.setRun(id, rejected: rejected)
        changed()
    }

    func stop() {
        drain()
        let dir = core.stop()
        changed()
        if let dir { report(dir) }
    }

    /// Writes the report in the background.
    func report(_ dir: URL) {
        guard writing.insert(dir.path).inserted else { return }
        Task.detached(priority: .userInitiated) {
            let error: String?
            do {
                _ = try writeReport(dir)
                error = nil
            } catch let e { error = e.localizedDescription }
            await MainActor.run {
                self.writing.remove(dir.path)
                if let error { self.message = "The report cannot be written: \(error)" }
            }
        }
    }
}

/// The clock of the session. While waiting packets are handled it shows their arrival time.
private final class SessionClock {
    private var fixed: Int64?
    private var latest: Int64 = 0
    var now: Int64 {
        latest = max(latest, fixed ?? monotonicNs())  // never backwards
        return latest
    }
    func replay(_ ns: Int64) { fixed = ns }
    func live() { fixed = nil }
}
