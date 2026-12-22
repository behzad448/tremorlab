import Foundation

/// Per-trial analysis of intraoperative testing, following `tremorlab/analysis/intraop.py`.
///
/// Two separate references, because lead insertion alone reduces tremor:
/// - stimulation effect: against the latest usable stim-off trial of the same task, track and
///   depth, recorded after insertion and before the trial;
/// - insertion effect: first stim-off trial after insertion against the last one before it.
/// Nothing here recommends a contact or a position.

let tremorSites = ["hand", "index", "wrist"]
let tapSites = ["index", "hand", "wrist"]

public func testedSite(_ sites: Set<String>, _ side: Side, tapping: Bool = false) -> String? {
    (tapping ? tapSites : tremorSites).map { side.prefix + $0 }.first { sites.contains($0) }
}

/// Measures of one sensor in one trial. `quality` is "ok" or the reason it is not.
public struct TrialMetrics {
    public var quality = "ok"
    public var gyroRmsDps = Double.nan
    public var accRmsG = Double.nan
    public var peakHz = Double.nan
    public var present = false
    public var tremorTimePct = Double.nan
    public var validPct = Double.nan
    public var movement = false
    public var tapping: TappingMetrics?
    public var ok: Bool { quality == "ok" }

    static func bad(_ why: String) -> TrialMetrics { TrialMetrics(quality: why) }
}

/// Gyro RMS below the tremor band. From the spectrum: the skirts of a band-pass filter let a
/// strong 4-5 Hz tremor through and would report it as movement.
func movementRms(_ arr: SensorArrays, _ fs: Double) -> Double {
    let s = welch(arr.gyro.map(centred), fs, valid: arr.valid(fs))
    guard !s.isEmpty else { return .nan }
    return (s.power(C.intraopMoveBand.0, C.intraopMoveBand.1) * (s.f[1] - s.f[0])).squareRoot()
}

public func trialMetrics(
    _ samples: [Sample], _ kind: Analysis, expectS: Double, t0Ns: Int64? = nil, fs: Double = C.fs
) -> TrialMetrics {
    guard samples.count >= 20, let arr = SensorArrays(samples, t0Ns: t0Ns, fs: fs) else {
        return .bad("no sensor data")
    }
    let dur = Double(arr.count) / fs
    if dur < C.intraopMinTrialS { return .bad("trial too short") }
    var out = TrialMetrics()
    if kind == .tapping {
        out.tapping = TappingMetrics(arr.gyro, fs: fs)
        out.validPct = 100 * (1 - mean(arr.gap.map { $0 ? 1 : 0 }))
    } else {
        let cut = arr.slice(from: arr.t[0] + C.intraopLeadInS, to: arr.t.last!)
        let m = TremorMetrics(cut, fs: fs)
        out.gyroRmsDps = m.gyroRmsDps
        out.accRmsG = m.accRmsG
        out.present = m.present
        out.peakHz = m.present ? m.gyroPeak.freq : .nan
        out.tremorTimePct = m.tremorTimePct
        out.validPct = m.validPct
        out.movement = kind != .kinetic && movementRms(cut, fs) > C.intraopMoveRmsDps
        if !out.gyroRmsDps.isFinite { out.quality = "sensor data incomplete" }
    }
    out.validPct *= min(1, dur / expectS)
    if out.validPct < C.intraopMinValidPct { out.quality = "too many gaps" }
    return out
}

public struct Trial: Identifiable {
    public var trial: Int
    public var name: String
    public var task: String
    public var side: String
    public var stage: Stage
    public var t0: Double
    public var t1: Double
    public var sinceOff: Double?
    public var stim: Stim
    public var accepted = true
    public var score: Score?
    public var corrected = false
    public var metrics: TrialMetrics?
    // filled by assess()
    public var status = ""
    public var reference: Int?
    public var reductionPct = Double.nan
    public var logRatio = Double.nan
    public var flags: [String] = []

    public var id: Int { trial }
    public var tag: String { String(format: "T%03d", trial) }
    var usable: Bool { accepted && metrics?.ok == true }
    func washed(_ minS: Double) -> Bool { sinceOff.map { $0 >= minS } ?? true }
}

public struct SideEffect: Identifiable {
    public var id: Int
    public var effect: String
    public var persistent: Bool
    public var trial: Int?
    public var stim: Stim
    public var side: String
    public var t: Double
    /// Transient paresthesia is not dose-limiting; every other effect is
    /// (convention of doi:10.3390/brainsci9020044).
    public var limiting: Bool { persistent || effect != "paresthesia" }
}

/// Finished trials in order, with corrections and reject decisions applied.
public func trials(from events: [Event]) -> [Trial] {
    var ends: [String: Double] = [:], rejected: [String: Bool] = [:]
    for e in events {
        if e.kind == "task_end" { ends[e.task] = e.t_s }
        if e.kind == "epoch_qc" { rejected[e.task] = e.data?["status"].string == "reject" }
    }
    var out: [Int: Trial] = [:]
    for e in events {
        guard let d = e.data, let n = d["trial"].int else { continue }
        if e.kind == "task_start", let end = ends[e.task], let stim = d["stim"].decode(Stim.self),
            let stage = Stage(rawValue: d["stage"].string ?? "")
        {
            out[n] = Trial(
                trial: n, name: e.task, task: d["task"].string ?? "", side: d["side"].string ?? "",
                stage: stage, t0: e.t_s, t1: end, sinceOff: d["since_off_s"].double, stim: stim,
                accepted: rejected[e.task] != true)
        } else if e.kind == "trial_update", out[n] != nil {
            if case .object(let o) = d, let s = o["score"] { out[n]!.score = s.decode(Score.self) }
            if let s = merged(out[n]!.stim, d["stim"]) {
                out[n]!.stim = s
                out[n]!.corrected = true
            }
        }
    }
    return out.values.sorted { $0.trial < $1.trial }
}

/// The Mac version stores only the corrected fields.
private func merged(_ stim: Stim, _ change: JSONValue) -> Stim? {
    guard case .object(let new) = change, !new.isEmpty, case .object(let old) = JSONValue.of(stim)
    else { return nil }
    return JSONValue.object(old.merging(new) { $1 }).decode(Stim.self)
}

/// Logged side effects. A trial whose settings were corrected takes its effects along.
public func sideEffects(from events: [Event]) -> [SideEffect] {
    let void = Set(events.filter { $0.kind == "side_effect_void" }.compactMap { $0.data?["id"].int })
    return events.compactMap { e in
        guard e.kind == "side_effect", let d = e.data, let id = d["id"].int, !void.contains(id),
            var stim = d["stim"].decode(Stim.self)
        else { return nil }
        let trial = d["trial"].int
        for u in events where u.kind == "trial_update" && trial != nil {
            if u.data?["trial"].int == trial, let s = merged(stim, u.data?["stim"] ?? .null) { stim = s }
        }
        return SideEffect(
            id: id, effect: d["effect"].string ?? "other", persistent: d["persistent"].bool ?? false,
            trial: trial, stim: stim, side: d["side"].string ?? "", t: e.t_s)
    }
}

private func judge(_ t: Trial, _ ref: Trial?, _ missing: String) -> (String, Double, Double) {
    guard let ref, let m = t.metrics, let r = ref.metrics else { return (missing, .nan, .nan) }
    if !r.present { return ("no tremor at reference", .nan, .nan) }
    let q = m.gyroRmsDps / r.gyroRmsDps
    return ("ok", 100 * (1 - q), log10(max(m.gyroRmsDps, 1e-6) / r.gyroRmsDps))
}

/// Status, reference, reduction and flags of every trial.
public func assess(_ trials: inout [Trial], kinds: [String: Analysis], washoutS: Double) {
    for i in trials.indices {
        var t = trials[i]
        let m = t.metrics ?? .bad("no sensor on the tested limb")
        (t.reference, t.reductionPct, t.logRatio, t.flags) = (nil, .nan, .nan, [])
        if m.movement { t.flags.append("movement") }
        if !t.washed(washoutS) {
            t.flags.append(t.stim.on ? "carry-over possible" : "washout incomplete")
        }
        if !t.accepted {
            t.status = "rejected"
        } else if !m.ok {
            t.status = m.quality
        } else if kinds[t.task] == .tapping {
            t.status = "see tapping measures"
        } else if !t.stim.on {
            t.status = t.stage == .preInsertion ? "before insertion" : "reference"
        } else {
            let off = trials[..<i].filter {
                $0.usable && !$0.stim.on && $0.stage != .preInsertion && $0.task == t.task
                    && $0.side == t.side && $0.stim.samePosition(t.stim)
            }
            let ref = off.last { $0.washed(washoutS) }
            let missing = off.isEmpty ? "no stim-off reference here" : "washout incomplete at reference"
            (t.status, t.reductionPct, t.logRatio) = judge(t, ref, missing)
            t.reference = ref?.trial
            if ref?.metrics?.movement == true { t.flags.append("movement at reference") }
        }
        trials[i] = t
    }
}

/// The stim-off trial that a new trial with these settings would be compared with.
public func usableReference(
    _ trials: [Trial], task: String, stim: Stim, side: Side, washoutS: Double
) -> Trial? {
    trials.last {
        $0.usable && !$0.stim.on && $0.stage != .preInsertion && $0.task == task
            && $0.side == side.rawValue && $0.stim.samePosition(stim) && $0.washed(washoutS)
    }.flatMap { $0.metrics?.present == true ? $0 : nil }
}

public struct InsertionEffect {
    public var stage: Stage
    public var task: String
    public var pre: Trial?
    public var post: Trial
    public var reductionPct: Double
    public var logRatio: Double
    public var status: String
}

public func insertionEffects(
    _ trials: [Trial], kinds: [String: Analysis], washoutS: Double
) -> [InsertionEffect] {
    let good = trials.filter {
        $0.usable && kinds[$0.task]?.isTremor == true && !$0.stim.on && $0.washed(washoutS)
    }
    var tasks: [String] = []
    for t in good where !tasks.contains(t.task) { tasks.append(t.task) }
    return [Stage.postMer, .postLead].flatMap { stage in
        tasks.compactMap { task in
            guard let post = good.first(where: { $0.stage == stage && $0.task == task }) else {
                return nil
            }
            let pre = good.last {
                $0.stage == .preInsertion && $0.task == task && $0.trial < post.trial
            }
            let (status, red, lr) = judge(post, pre, "no trial before insertion")
            return InsertionEffect(
                stage: stage, task: task, pre: pre, post: post, reductionPct: red, logRatio: lr,
                status: status)
        }
    }
}

public struct Threshold: Sendable {
    public var cut: Double
    public var amplitude: Double  // NaN: not reached
    public var held: Bool  // false: a higher amplitude fell below the cut again
}

/// Reduction against amplitude for one contact configuration.
public struct DoseResponse: Identifiable {
    public var stim: Stim  // amplitude is not meaningful
    public var side: String
    public var curve: [(amplitude: Double, reduction: Double, n: Int)]
    public var effects: [SideEffect]
    public var maxTested: Double
    public var sideEffectThreshold: Double
    public var thresholds: [Threshold]
    public var window: Double { sideEffectThreshold - thresholds[0].amplitude }
    public var id: String {
        "\(side) \(stim.target) \(stim.place) \(stim.contacts) \(stim.unit) \(pulse)"
    }
    public var pulse: String { "\(number(stim.pulse_width_us)) us, \(number(stim.frequency_hz)) Hz" }
}

/// Core task only. Repeats at one amplitude are averaged. A threshold is the lowest tested
/// amplitude that reaches the cut.
public func doseResponses(_ trials: [Trial], _ effects: [SideEffect], coreTask: String)
    -> [DoseResponse]
{
    struct Key: Hashable {
        var side: String, stim: String
        init(_ side: String, _ s: Stim) {
            self.side = side
            stim = [s.target, s.track, "\(s.depth_mm)", s.cathode, s.anode, s.unit,
                "\(s.pulse_width_us)", "\(s.frequency_hz)"].joined(separator: "|")
        }
    }
    let on = trials.filter { $0.stim.on && $0.accepted }
    let se = effects.filter { $0.stim.on }
    var keys: [(Key, Stim, String)] = []
    for (side, s) in on.map({ ($0.side, $0.stim) }) + se.map({ ($0.side, $0.stim) }) {
        let k = Key(side, s)
        if !keys.contains(where: { $0.0 == k }) { keys.append((k, s, side)) }
    }
    return keys.map { key, stim, side in
        let mine = on.filter { Key($0.side, $0.stim) == key }
        let mineSe = se.filter { Key($0.side, $0.stim) == key }
        var by: [Double: [Double]] = [:]
        for t in mine where t.task == coreTask && t.status == "ok" {
            by[t.stim.amplitude, default: []].append(t.reductionPct)
        }
        let curve = by.keys.sorted().map { (amplitude: $0, reduction: mean(by[$0]!), n: by[$0]!.count) }
        let tested = mine.map(\.stim.amplitude) + mineSe.map(\.stim.amplitude)
        return DoseResponse(
            stim: stim, side: side, curve: curve, effects: mineSe, maxTested: tested.max() ?? 0,
            sideEffectThreshold: mineSe.filter(\.limiting).map(\.stim.amplitude).min() ?? .nan,
            thresholds: C.intraopReductionCuts.map { cut in
                let hit = curve.first { $0.reduction >= cut }?.amplitude
                let held = curve.allSatisfy { $0.amplitude < (hit ?? .infinity) || $0.reduction >= cut }
                return Threshold(cut: cut, amplitude: hit ?? .nan, held: held)
            })
    }
}
