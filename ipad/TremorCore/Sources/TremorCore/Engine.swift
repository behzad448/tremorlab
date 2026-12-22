import Foundation

/// Everything behind the screen: sensors, the running session and its numbers. Call it from one
/// thread. No UI and no Bluetooth in here; the app feeds bytes in and reads the state.
public final class Engine {
    public let root: URL
    private let clock: () -> Int64
    public private(set) var sensors: [Int: SensorStream] = [:]
    public private(set) var recording: Recording?
    /// Folder of the session that was closed last.
    public private(set) var lastSession: URL?
    /// Timed protocols and free run
    public private(set) var runs: [Run] = []
    /// Intraoperative session. Stays readable after the session is closed.
    public private(set) var intraop: IntraopRunner?
    public private(set) var trials: [Trial] = []
    public private(set) var effects: [SideEffect] = []
    public private(set) var doses: [DoseResponse] = []
    public private(set) var sites: [Int: String] = [:]
    /// Called with stage and amplitude after each change, for the simulator.
    public var onStim: ((Stage, Double) -> Void)?

    private var buffer: [Int: [Sample]] = [:]
    private var seenEvents = 0
    private var metrics: [Int: TrialMetrics] = [:]

    public init(root: URL, clock: @escaping () -> Int64 = monotonicNs) {
        self.root = root
        self.clock = clock
    }

    public var now: Int64 { clock() }
    public var active: Bool { recording != nil }
    public var runner: ProtocolRunner? { recording?.runner }

    // MARK: sensors

    public func ingest(node: Int, _ data: [UInt8], ns: Int64) {
        let s = sensors[node] ?? SensorStream(node: node)
        sensors[node] = s
        let new = s.feed(data, ns: ns)
        guard let rec = recording, !new.isEmpty else { return }
        rec.add(new)
        if let t = rec.runner.current, !t.openEnded { buffer[node, default: []] += new }
    }

    public func forget(node: Int) { sensors[node] = nil }
    public func forgetAll() { sensors = [:] }

    // MARK: sessions

    private func begin(_ meta: SessionMeta, _ runner: ProtocolRunner) throws {
        precondition(recording == nil)
        recording = try Recording(root: root, meta: meta, runner: runner)
        lastSession = nil
        sites = Dictionary(
            uniqueKeysWithValues: meta.sensor_map.filter { $0.value != unusedSite }
                .map { (Int($0.key)!, $0.value) })
        (runs, trials, effects, doses, metrics, buffer) = ([], [], [], [], [:], [:])
        intraop = runner as? IntraopRunner
        seenEvents = 0
        update()
    }

    /// `meta`: patient, medication, DBS state, notes, sensor map and port filled in.
    public func start(_ spec: ProtocolSpec, _ meta: SessionMeta) throws {
        var meta = meta
        meta.protocol = spec.name
        let used = meta.sensor_map.filter { $0.value != unusedSite }.compactMap { Int($0.key) }
        meta.recorded_nodes = used.count < meta.sensor_map.count ? used.sorted() : nil
        try begin(meta, ProtocolRunner(spec, clock: clock))
    }

    public func startIntraop(
        _ battery: ProtocolSpec, side: Side, target: String, _ meta: SessionMeta
    ) throws {
        var meta = meta
        let r = IntraopRunner(battery, side: side, target: target, clock: clock)
        meta.protocol = battery.name
        meta.intraop = IntraopMeta(battery, r.settings, side: side, target: target)
        try begin(meta, r)
    }

    /// Why a session cannot start with this sensor map; nil when it can.
    public static func problem(patient: String, map: [String: String], side: Side?, intraop: Bool)
        -> String?
    {
        if !isPseudonym(patient) {
            return "Pseudonym: 1-32 letters, digits, _ or -. No names or record numbers."
        }
        let used = map.values.filter { $0 != unusedSite }
        if used.isEmpty { return "Connect a sensor and give it a site." }
        if let twice = used.first(where: { s in used.filter { $0 == s }.count > 1 }) {
            return "Two sensors are set to \(twice)."
        }
        if intraop {
            guard let side else { return "Choose the tested arm." }
            if testedSite(Set(used), side) == nil {
                return "No sensor is on the \(side.rawValue) hand, index finger or wrist."
            }
        }
        return nil
    }

    /// Any action on the runner goes through here, so that it is saved and evaluated.
    public func act<R: ProtocolRunner>(_ type: R.Type = ProtocolRunner.self, _ f: (R) -> Void) {
        guard let r = recording?.runner as? R else { return }
        r.tick()
        update()
        f(r)
        update()
    }

    /// Call often: ends tasks whose time is over.
    public func tick() { act { _ in } }

    @discardableResult
    public func stop() -> URL? {
        guard let rec = recording else { return nil }
        rec.close()
        update()
        recording = nil
        lastSession = rec.dir
        return rec.dir
    }

    public func setRun(_ id: Int, rejected: Bool) {
        guard let rec = recording, let r = runs.first(where: { $0.id == id }), r.t1 != nil else { return }
        rec.runner.events.append(
            .qc(rec.runner.elapsed, r.task.name, epoch: r.t0, rejected ? "reject" : "accept"))
        update()
    }

    private func update() {
        guard let rec = recording else { return }
        let new = rec.runner.events.dropFirst(seenEvents)
        guard !new.isEmpty else { return }
        seenEvents = rec.runner.events.count
        rec.save()
        if intraop != nil { updateIntraop(new) } else { updateRuns(new) }
    }

    private func updateRuns(_ new: ArraySlice<Event>) {
        let old = runs
        runs = TremorCore.runs(from: runner!.events, tasks: runner!.spec.tasks)
        for i in old.indices { runs[i].metrics = old[i].metrics }
        if new.contains(where: { $0.kind == "task_end" }),
            let i = runs.lastIndex(where: { $0.t1 != nil && $0.metrics.isEmpty })
        {
            runs[i].metrics = buffer.keys.sorted().compactMap { n in
                sites[n].flatMap { RunMetrics(buffer[n]!, site: $0, task: runs[i].task) }
            }
            buffer = [:]
        }
    }

    private func updateIntraop(_ new: ArraySlice<Event>) {
        guard let r = intraop else { return }
        if new.contains(where: { $0.kind == "task_end" }) {
            let n = r.spec.tasks.count
            let name = r.spec.tasks[n - 1]
            let main = mainSite(tapping: name.analysis == .tapping)
            let node = sites.first { $0.value == main }?.key
            let end = new.last { $0.kind == "task_end" }!.t_s
            metrics[n] = trialMetrics(
                node.flatMap { buffer[$0] } ?? [], name.analysis, expectS: end - r.taskT0)
            buffer = [:]
        }
        let kinds = Dictionary(uniqueKeysWithValues: r.battery.tasks.map { ($0.name, $0.analysis) })
        trials = TremorCore.trials(from: r.events)
        for i in trials.indices { trials[i].metrics = metrics[trials[i].trial] }
        assess(&trials, kinds: kinds, washoutS: r.settings.washout_min_s)
        effects = TremorCore.sideEffects(from: r.events)
        doses = doseResponses(trials, effects, coreTask: r.battery.coreTask.name)
        onStim?(r.stage, r.stim.amplitude)
    }

    // MARK: intraoperative numbers

    public func mainSite(tapping: Bool = false) -> String? {
        intraop.flatMap { testedSite(Set(sites.values), $0.side, tapping: tapping) }
    }
    public var mainNode: Int? {
        let site = mainSite()
        return sites.first { $0.value == site }?.key
    }

    /// The trial that the live bar is compared with: the stim-off reference here, or before the
    /// first one the last trial before insertion.
    public func reference(task: String) -> Trial? {
        guard let r = intraop else { return nil }
        if let ref = usableReference(
            trials, task: task, stim: r.stim, side: r.side, washoutS: r.settings.washout_min_s)
        {
            return ref
        }
        guard r.stage == .postMer || r.stage == .postLead else { return nil }
        return trials.last { $0.task == task && $0.status == "before insertion" }
    }

    /// Spectrum of the last seconds of one sensor. Nil without fresh data.
    public func live(node: Int, seconds: Double = 5, gyro: Bool = true) -> LiveSpectrum? {
        guard let s = sensors[node], let l = s.samples.last, now - l.ns < 1_000_000_000 else { return nil }
        return LiveSpectrum(Array(s.last(seconds, now: now)), gyro: gyro)
    }
}
