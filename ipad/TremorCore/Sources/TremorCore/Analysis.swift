import Foundation

/// Measures of one sensor in one run of a task.
public struct RunMetrics {
    public var node: Int
    public var site: String
    public var tremor: TremorMetrics?
    public var tapping: TappingMetrics?
    public var rateHz: Double
    public var nGaps: Int
    public var validPct: Double

    /// Nil under 2 s of data. Gait has no measures in this version; its data are kept.
    init?(_ samples: [Sample], site: String, task: TaskSpec) {
        guard let node = samples.first?.node, let arr = SensorArrays(samples),
            Double(arr.count) >= 2 * C.fs
        else { return nil }
        self.node = node
        self.site = site
        rateHz = arr.rateHz
        nGaps = arr.nGaps
        validPct = 100 * mean(arr.valid().map { $0 ? 1 : 0 })
        if task.analysis.isTremor { tremor = TremorMetrics(arr) }
        // both hands carry sensors, only the one under test is tapping
        let sides = Side(rawValue: task.side).map { [$0] } ?? Side.allCases
        let limb = sides.flatMap { s in tapSites.map { s.prefix + $0 } }
        if task.analysis == .tapping, limb.contains(site) { tapping = TappingMetrics(arr.gyro) }
    }
}

/// One run of a task of a timed protocol.
public struct Run: Identifiable {
    public var id: Int
    public var task: TaskSpec
    public var t0: Double
    public var t1: Double?
    public var rejected = false
    public var metrics: [RunMetrics] = []
}

/// Runs in order, from the events of a session.
func runs(from events: [Event], tasks: [TaskSpec]) -> [Run] {
    var out: [Run] = []
    for e in events {
        switch e.kind {
        case "task_start":
            guard let t = tasks.first(where: { $0.name == e.task }) else { continue }
            out.append(Run(id: out.count + 1, task: t, t0: e.t_s))
        case "task_end":
            if let i = out.lastIndex(where: { $0.task.name == e.task && $0.t1 == nil }) { out[i].t1 = e.t_s }
        case "epoch_qc":
            let t0 = e.data?["epoch_t0"].double ?? -1
            if let i = out.firstIndex(where: { $0.task.name == e.task && abs($0.t0 - t0) < 1e-3 }) {
                out[i].rejected = e.data?["status"].string == "reject"
            }
        default: break
        }
    }
    return out
}

public struct TimedResult {
    public var session: StoredSession
    public var events: [Event]
    public var runs: [Run]

    public init(_ s: StoredSession) throws {
        session = s
        events = try s.events()
        runs = TremorCore.runs(from: events, tasks: s.meta.tasks)
        let rows = Dictionary(grouping: try s.samples(), by: \.run)
        for i in runs.indices {
            let mine = (rows[i] ?? []).map(\.sample)
            let by = Dictionary(grouping: mine, by: \.node)
            runs[i].metrics = by.keys.sorted().compactMap { n in
                let site = s.meta.sensor_map["\(n)"] ?? "node \(n)"
                return site == unusedSite ? nil : RunMetrics(by[n]!, site: site, task: runs[i].task)
            }
        }
    }
}

public struct IntraopResult {
    public var meta: SessionMeta
    public var cfg: IntraopMeta
    public var trials: [Trial]
    public var effects: [SideEffect]
    public var insertion: [InsertionEffect]
    public var doses: [DoseResponse]
    public var site: String?
    public var tapSite: String?

    public init?(_ s: StoredSession) throws {
        guard let cfg = s.meta.intraop else { return nil }
        meta = s.meta
        self.cfg = cfg
        let events = try s.events()
        let rows = Dictionary(grouping: try s.samples(), by: \.run)
        let nodes = Set(rows.filter { $0.key != Record.noRun }.values.joined().map { "\($0.sample.node)" })
        let sites = s.meta.sensor_map.filter { nodes.contains($0.key) && $0.value != unusedSite }
        let have = Set(sites.values)
        site = testedSite(have, cfg.side)
        tapSite = testedSite(have, cfg.side, tapping: true)
        trials = TremorCore.trials(from: events)
        for i in trials.indices {
            let kind = cfg.kinds[trials[i].task] ?? .none
            let main = kind == .tapping ? tapSite : site
            guard let node = sites.first(where: { $0.value == main })?.key else { continue }
            let mine = (rows[trials[i].trial - 1] ?? []).map(\.sample).filter { "\($0.node)" == node }
            trials[i].metrics = trialMetrics(mine, kind, expectS: trials[i].t1 - trials[i].t0)
        }
        effects = TremorCore.sideEffects(from: events)
        assess(&trials, kinds: cfg.kinds, washoutS: cfg.washout_min_s)
        insertion = insertionEffects(trials, kinds: cfg.kinds, washoutS: cfg.washout_min_s)
        doses = doseResponses(trials, effects, coreTask: cfg.core_task)
    }
}
