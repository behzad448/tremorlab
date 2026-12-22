import Foundation

public enum Stage: String, Codable, CaseIterable, Sendable {
    case preInsertion = "pre_insertion"
    case postMer = "post_mer"
    case postLead = "post_lead"
    case stimulation, washout, final

    public var title: String {
        switch self {
        case .preInsertion: "Before insertion"
        case .postMer: "After MER, stim off"
        case .postLead: "Lead in, stim off"
        case .stimulation: "Stimulation steps"
        case .washout: "Washout"
        case .final: "Final lead check"
        }
    }
    var allowsStimulation: Bool { self == .stimulation || self == .final }
}

public let sideEffects = [
    "paresthesia", "dysarthria", "capsular", "oculomotor", "phosphenes", "ataxia", "other",
]
public let tracks = ["central", "anterior", "posterior", "medial", "lateral"]
public let scoreScales = ["MDS-UPDRS", "TETRAS", "FTM"]
public let maxAmplitude = 10.0

/// Settings typed in by the operator. Amplitude 0 means stimulation off.
public struct Stim: Codable, Equatable, Sendable {
    public var target = ""
    public var track = "central"
    public var depth_mm = 0.0  // relative to target, positive above
    public var cathode = "0"
    public var anode = "case"
    public var amplitude = 0.0
    public var unit = "mA"
    public var pulse_width_us = 60.0
    public var frequency_hz = 130.0

    public var on: Bool { amplitude > 0 }
    public var contacts: String { "\(cathode)-/\(anode)+" }
    public var place: String { "\(track) \(signed(depth_mm))" }
    public var amplitudeText: String { on ? "\(number(amplitude)) \(unit)" : "off" }
    public var label: String {
        on ? "\(place) mm, \(contacts), \(amplitudeText)" : "\(place) mm, off"
    }
    func samePosition(_ o: Stim) -> Bool { track == o.track && depth_mm == o.depth_mm }
    func sameContacts(_ o: Stim) -> Bool {
        samePosition(o) && cathode == o.cathode && anode == o.anode
    }
}

public func number(_ v: Double) -> String {
    v.isFinite ? String(format: "%g", v) : "-"
}
public func fixed(_ v: Double?, _ digits: Int = 1) -> String {
    guard let v, v.isFinite else { return "-" }
    return String(format: "%.\(digits)f", v)
}
func signed(_ v: Double) -> String { String(format: "%+.1f", v) }

/// Clinician score of one trial.
public struct Score: Codable, Equatable, Sendable {
    public var scale: String
    public var item: String
    public var value: Double
    public init(scale: String, item: String, value: Double) {
        self.scale = scale
        self.item = item
        self.value = value
    }
}

/// Trials started by the operator. Every trial is its own task ("T007_rest_counting") and
/// carries the settings in force, so runs at different settings are never pooled.
/// Nothing here talks to the stimulator.
public final class IntraopRunner: ProtocolRunner {
    public let battery: ProtocolSpec
    public let settings: IntraopSettings
    public let side: Side
    public private(set) var stim: Stim
    public private(set) var stage = Stage.preInsertion
    private var offT: Double?  // when stimulation last stopped; nil: never on yet
    private var effectCount = 0

    public init(
        _ battery: ProtocolSpec, side: Side, target: String,
        clock: @escaping () -> Int64 = monotonicNs
    ) {
        guard let s = battery.intraop else { preconditionFailure("not an intraoperative battery") }
        self.battery = battery
        settings = s
        self.side = side
        stim = Stim(
            target: target, unit: s.amplitude_unit, pulse_width_us: s.pulse_width_us,
            frequency_hz: s.frequency_hz)
        var empty = battery
        empty.tasks = []
        super.init(empty, clock: clock)
    }

    public var running: Bool { current != nil }

    /// Seconds since stimulation stopped. Nil while it is on or was never on.
    public var sinceOff: Double? { stim.on ? nil : offT.map { elapsed - $0 } }
    public var washoutLeft: Double { sinceOff.map { max(0, settings.washout_min_s - $0) } ?? 0 }

    override public func start() {
        super.start()  // no tasks yet: undo the end of an empty protocol
        events.removeAll { $0.kind == "session_end" }
        done = false
        index = -1
        log("stage", "", stage.rawValue, t: 0)
        logStim(0)
    }

    override public func tick() {
        guard let t = current, taskElapsed >= t.duration_s else { return }
        end(taskT0 + t.duration_s)
    }

    public func beginTrial(_ name: String) {
        guard !done, !running, var task = battery.tasks.first(where: { $0.name == name })
        else { return }
        let now = elapsed, n = spec.tasks.count + 1
        task.name = String(format: "T%03d_", n) + name
        task.side = side.rawValue
        spec.tasks.append(task)
        index = n - 1
        taskT0 = now
        log(
            "task_start", task.name, t: now,
            .object([
                "trial": .number(Double(n)), "task": .string(name), "side": .string(side.rawValue),
                "stage": .string(stage.rawValue), "stim": .of(stim),
                "since_off_s": .opt(offT.map { rounded(now - $0, 2) }),
            ]))
    }

    public func endTrial() { if running { end(elapsed) } }

    private func end(_ t: Double) {
        let name = spec.tasks[index].name
        index = -1
        log("task_end", name, t: t)
    }

    /// Reject or restore the last trial. A running one is stopped first.
    public func setLastTrial(rejected: Bool) {
        guard let name = spec.tasks.last?.name else { return }
        endTrial()
        events.append(.qc(elapsed, name, epoch: taskT0, rejected ? "reject" : "accept"))
    }

    /// Clinician score and corrected settings. Stimulation cannot be turned from on to off here.
    public func updateTrial(_ trial: Int, score: Score?, stim new: Stim?) {
        guard spec.tasks.indices.contains(trial - 1) else { return }
        var d: [String: JSONValue] = ["trial": .number(Double(trial))]
        d["score"] = score.map { .of($0) } ?? .null
        if let new { d["stim"] = .of(new) }
        log("trial_update", spec.tasks[trial - 1].name, "", .object(d))
    }

    public func setStage(_ s: Stage) {
        guard !running, !done, s != stage else { return }
        if !s.allowsStimulation, stim.on {
            var off = stim
            off.amplitude = 0
            apply(off)
        }
        stage = s
        log("stage", "", s.rawValue)
    }

    /// Change the logged settings. Refused during a trial. A move of track, depth or contacts
    /// without a new amplitude means stimulation was stopped for it.
    public func setStim(_ change: Stim) {
        guard !running, !done else { return }
        var new = change
        new.amplitude = rounded(min(maxAmplitude, max(0, new.amplitude)), 2)
        if !new.sameContacts(stim), new.amplitude == stim.amplitude { new.amplitude = 0 }
        if new == stim || (new.on && stage == .preInsertion) { return }
        apply(new)
        if new.on, !stage.allowsStimulation {
            stage = .stimulation
            log("stage", "", stage.rawValue)
        }
    }

    /// Stimulation has been switched off: end a running trial and start the timer.
    public func startWashout() {
        guard stim.on, !done else { return }
        endTrial()
        if stage == .final {
            var off = stim
            off.amplitude = 0
            apply(off)
        } else {
            setStage(.washout)
        }
    }

    private func apply(_ new: Stim) {
        let now = elapsed
        if stim.on, !new.on { offT = now }
        stim = new
        logStim(now)
    }

    private func logStim(_ t: Double) {
        log("stim", current?.name ?? "", stim.label, t: t, .of(stim))
    }

    public func addSideEffect(_ name: String, persistent: Bool) {
        guard !done, sideEffects.contains(name) else { return }
        effectCount += 1
        log(
            "side_effect", current?.name ?? "", name,
            .object([
                "id": .number(Double(effectCount)), "effect": .string(name),
                "persistent": .bool(persistent), "note": .string(""),
                "side": .string(side.rawValue),
                "trial": running ? .number(Double(spec.tasks.count)) : .null, "stim": .of(stim),
            ]))
    }

    public func undoSideEffect() {
        let void = Set(events.filter { $0.kind == "side_effect_void" }.compactMap { $0.data?["id"].int })
        let ids = events.filter { $0.kind == "side_effect" }.compactMap { $0.data?["id"].int }
        guard let last = ids.last(where: { !void.contains($0) }) else { return }
        log("side_effect_void", "", "", .object(["id": .number(Double(last))]))
    }

    // A fixed sequence does not exist here.
    override public func skip() { endTrial() }
    override public func rejectCurrent(repeating: Bool) { if running { setLastTrial(rejected: true) } }
}
