import Foundation

/// Session on disk: sessions/<patient>/<yyyyMMdd_HHmmss>/{samples.bin, meta.json, events.json}.
/// meta.json and events.json have the layout of the Mac version. samples.bin holds the raw
/// counts and is appended as data arrive, so a crash loses at most the last second.
public struct SessionMeta: Codable, Sendable {
    public var format = "tremorlab-ipad-1"
    public var patient: String
    public var `protocol`: String
    public var medication = "NA"
    public var dbs = "NA"
    public var dbs_settings = ""
    public var notes = ""
    public var sensor_map: [String: String] = [:]
    public var demux = "ble"
    public var port = ""
    public var nominal_hz = C.fs
    public var t0_ns: Int64 = 0
    public var started = ""
    public var ended = ""
    public var app_version = coreVersion
    public var tasks: [TaskSpec] = []
    public var recorded_nodes: [Int]?
    public var intraop: IntraopMeta?

    public init(patient: String, protocol name: String) {
        self.patient = patient
        self.protocol = name
    }
    public var simulated: Bool { port.hasPrefix("sim:") }
}

public struct IntraopMeta: Codable, Sendable {
    public struct Kind: Codable, Sendable {
        public var name: String
        public var analysis: Analysis
    }
    public var side: Side
    public var target: String
    public var washout_min_s: Double
    public var core_task: String
    public var tasks: [Kind]

    init(_ b: ProtocolSpec, _ s: IntraopSettings, side: Side, target: String) {
        self.side = side
        self.target = target
        washout_min_s = s.washout_min_s
        core_task = b.coreTask.name
        tasks = b.tasks.map { Kind(name: $0.name, analysis: $0.analysis) }
    }
    public var kinds: [String: Analysis] {
        Dictionary(uniqueKeysWithValues: tasks.map { ($0.name, $0.analysis) })
    }
}

public let coreVersion = "ipad-0.1.0"

/// One record of samples.bin, 32 bytes little endian:
/// int64 host_ts_ns, uint16 sensor, uint16 run (65535: between runs),
/// 9 x int16 raw counts, 2 bytes zero. Run k belongs to the k-th task_start event, from 0.
enum Record {
    static let size = 32
    static let noRun = 0xFFFF

    static func append(_ s: Sample, run: Int, to d: inout Data) {
        withUnsafeBytes(of: s.ns.littleEndian) { d.append(contentsOf: $0) }
        let words = [UInt16(s.node), UInt16(run)] + s.raw.map { UInt16(bitPattern: $0) } + [0]
        for w in words { withUnsafeBytes(of: w.littleEndian) { d.append(contentsOf: $0) } }
    }

    static func read(_ d: Data) -> [(run: Int, sample: Sample)] {
        d.withUnsafeBytes { b in
            (0..<b.count / size).map { i in
                let o = i * size
                func u16(_ k: Int) -> UInt16 {
                    UInt16(littleEndian: b.loadUnaligned(fromByteOffset: o + 8 + 2 * k, as: UInt16.self))
                }
                let ns = Int64(littleEndian: b.loadUnaligned(fromByteOffset: o, as: Int64.self))
                let raw = (2..<11).map { Int16(bitPattern: u16($0)) }
                return (Int(u16(1)), Sample(node: Int(u16(0)), ns: ns, raw: raw))
            }
        }
    }
}

private let json: JSONEncoder = {
    let e = JSONEncoder()
    e.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    return e
}()

func timestamp(_ format: String, _ d: Date = Date()) -> String {
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_US_POSIX")
    f.dateFormat = format
    return f.string(from: d)
}

/// Owns runner and files of one session.
public final class Recording {
    public let dir: URL
    public private(set) var meta: SessionMeta
    public let runner: ProtocolRunner
    private let file: FileHandle
    private var pending = Data()
    private var savedEvents = 0
    /// First write error; the session goes on, and the screen shows it.
    public private(set) var error: String?

    public init(root: URL, meta: SessionMeta, runner: ProtocolRunner) throws {
        precondition(isPseudonym(meta.patient))
        let base = root.appendingPathComponent(meta.patient)
        let stamp = timestamp("yyyyMMdd_HHmmss")
        var d = base.appendingPathComponent(stamp), k = 1
        while FileManager.default.fileExists(atPath: d.path) {  // never overwrite
            d = base.appendingPathComponent("\(stamp)_\(k)")
            k += 1
        }
        try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        let bin = d.appendingPathComponent("samples.bin")
        try Data().write(to: bin)
        file = try FileHandle(forWritingTo: bin)
        dir = d
        self.runner = runner
        self.meta = meta
        runner.start()
        self.meta.t0_ns = runner.t0Ns
        self.meta.started = timestamp("yyyy-MM-dd'T'HH:mm:ss")
        save()
    }

    /// Store samples under the current run.
    public func add(_ samples: [Sample]) {
        let run = runner.current == nil ? Record.noRun : runner.runCount - 1
        for s in samples where meta.recorded_nodes?.contains(s.node) ?? true {
            Record.append(s, run: run, to: &pending)
        }
        if pending.count >= 16_000 { flush() }
    }

    /// After every action: a trial's settings must survive a crash that comes seconds later.
    public func save() {
        guard savedEvents != runner.events.count || savedEvents == 0 else { return }
        flush()
        meta.tasks = runner.spec.tasks
        attempt {
            try json.encode(meta).write(to: dir.appendingPathComponent("meta.json"), options: .atomic)
            try json.encode(runner.events)
                .write(to: dir.appendingPathComponent("events.json"), options: .atomic)
            savedEvents = runner.events.count
        }
    }

    public func close() {
        runner.stop()
        meta.ended = timestamp("yyyy-MM-dd'T'HH:mm:ss")
        savedEvents = 0
        save()
        attempt { try file.close() }
    }

    public func flush() {
        guard !pending.isEmpty else { return }
        attempt {
            try file.write(contentsOf: pending)
            pending.removeAll(keepingCapacity: true)
        }
    }

    private func attempt(_ f: () throws -> Void) {
        do { try f() } catch { self.error = self.error ?? "Saving failed: \(error.localizedDescription)" }
    }
}

/// A finished (or interrupted) session.
public struct StoredSession: Identifiable {
    public var dir: URL
    public var meta: SessionMeta
    public var id: String { dir.path }
    public var reportURL: URL { dir.appendingPathComponent("report.html") }

    public init(dir: URL) throws {
        self.dir = dir
        meta = try JSONDecoder().decode(
            SessionMeta.self, from: Data(contentsOf: dir.appendingPathComponent("meta.json")))
    }

    public func events() throws -> [Event] {
        try JSONDecoder().decode(
            [Event].self, from: Data(contentsOf: dir.appendingPathComponent("events.json")))
    }

    public func samples() throws -> [(run: Int, sample: Sample)] {
        Record.read(try Data(contentsOf: dir.appendingPathComponent("samples.bin"), options: .mappedIfSafe))
    }

    /// Newest first.
    public static func list(_ root: URL) -> [StoredSession] {
        let fm = FileManager.default
        func inside(_ u: URL) -> [URL] {
            (try? fm.contentsOfDirectory(at: u, includingPropertiesForKeys: nil)) ?? []
        }
        return inside(root).flatMap(inside).compactMap { try? StoredSession(dir: $0) }
            .sorted { ($0.dir.lastPathComponent, $0.id) > ($1.dir.lastPathComponent, $1.id) }
    }
}
