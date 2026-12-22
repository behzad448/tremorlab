import Foundation

public struct Event: Codable, Equatable, Sendable {
    public var kind: String
    public var t_s: Double
    public var task: String
    public var label: String
    public var data: JSONValue?

    init(_ kind: String, _ t: Double, _ task: String = "", _ label: String = "", _ data: JSONValue? = nil) {
        self.kind = kind
        t_s = rounded(t, 4)
        self.task = task
        self.label = label
        self.data = data
    }

    /// Decision on one run of a task. The last one per run wins.
    static func qc(_ t: Double, _ task: String, epoch t0: Double, _ status: String) -> Event {
        Event(
            "epoch_qc", t, task, status,
            .object([
                "epoch_t0": .number(rounded(t0, 4)), "status": .string(status), "trim": .null,
                "note": .string(""),
            ]))
    }
}

/// Seconds on a clock that keeps running while the iPad sleeps. Samples use the same clock.
public func monotonicNs() -> Int64 {
    var t = timespec()
    clock_gettime(CLOCK_MONOTONIC, &t)
    return Int64(t.tv_sec) * 1_000_000_000 + Int64(t.tv_nsec)
}

/// Walks through the tasks of a protocol on a clock and records what happened.
public class ProtocolRunner {
    public internal(set) var spec: ProtocolSpec
    public internal(set) var events: [Event] = []
    public internal(set) var index = -1
    public internal(set) var taskT0 = 0.0
    public internal(set) var done = false
    public private(set) var t0Ns: Int64 = 0
    /// Runs started so far. A repeated task is a new run.
    public private(set) var runCount = 0
    private let clock: () -> Int64

    public init(_ spec: ProtocolSpec, clock: @escaping () -> Int64 = monotonicNs) {
        self.spec = spec
        self.clock = clock
    }

    public var current: TaskSpec? {
        done || !spec.tasks.indices.contains(index) ? nil : spec.tasks[index]
    }
    public var elapsed: Double { Double(clock() - t0Ns) / 1e9 }
    public var taskElapsed: Double { current == nil ? 0 : elapsed - taskT0 }

    @discardableResult
    func log(
        _ kind: String, _ task: String = "", _ label: String = "", t: Double? = nil,
        _ data: JSONValue? = nil
    ) -> Event {
        let e = Event(kind, t ?? elapsed, task, label, data)
        events.append(e)
        if kind == "task_start" { runCount += 1 }
        return e
    }

    public func start() {
        t0Ns = clock()
        log("session_start", t: 0)
        enter(0, 0)
    }

    private func enter(_ i: Int, _ t: Double) {
        index = i
        taskT0 = t
        if i >= spec.tasks.count {
            done = true
            log("session_end", t: t)
        } else {
            log("task_start", spec.tasks[i].name, t: t)
        }
    }

    /// Move on when the time of the task is over.
    public func tick() {
        while let t = current, !t.openEnded, elapsed >= taskT0 + t.duration_s {
            let end = taskT0 + t.duration_s
            log("task_end", t.name, t: end)
            enter(index + 1, end)
        }
    }

    public func skip() {
        guard let t = current else { return }
        let now = elapsed
        log("skip", t.name, t: now)
        log("task_end", t.name, t: now)
        enter(index + 1, now)
    }

    /// Reject the running task; repeat it or go on to the next.
    public func rejectCurrent(repeating: Bool) {
        guard let t = current else { return }
        let now = elapsed
        events.append(.qc(now, t.name, epoch: taskT0, "reject"))
        log("task_end", t.name, t: now)
        enter(repeating ? index : index + 1, now)
    }

    public func marker() { log("marker", current?.name ?? "", "touch") }

    public func stop() {
        guard !done else { return }
        let now = elapsed
        if let t = current { log("task_end", t.name, t: now) }
        done = true
        log("session_end", t: now)
    }
}
