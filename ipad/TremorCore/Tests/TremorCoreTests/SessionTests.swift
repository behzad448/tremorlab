import XCTest

@testable import TremorCore

/// Sensor bytes to report, on a hand-driven clock.
final class SessionTests: XCTestCase {
    var now: Int64 = 1_000_000_000
    var root: URL!
    var engine: Engine!
    var sim: Simulator!

    override func setUp() {
        root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        engine = Engine(root: root, clock: { self.now })
    }
    override func tearDown() { try? FileManager.default.removeItem(at: root) }

    func use(_ s: Simulator.Scenario) {
        sim = Simulator(s)
        engine.onStim = { [sim] in sim!.follow($0, $1) }
        run(2)
    }
    func run(_ seconds: Double) {
        for _ in 0..<Int(seconds / 0.03) {
            now += 30_000_000
            engine.tick()
            for n in 1...sim.scenario.nodes {
                for f in sim.frames(node: n, until: Double(now) / 1e9) {
                    engine.ingest(node: n, f, ns: now + Int64.random(in: 0..<2_000_000))
                }
            }
        }
    }
    func meta(_ template: String, drop: Set<Int> = []) -> SessionMeta {
        var m = SessionMeta(patient: "P1", protocol: "")
        for (i, s) in siteTemplates[template]!.enumerated() where i < sim.scenario.nodes {
            m.sensor_map["\(i + 1)"] = drop.contains(i + 1) ? unusedSite : s
        }
        return m
    }
    func act(_ f: (IntraopRunner) -> Void) { engine.act(IntraopRunner.self, f) }
    func set(_ change: @escaping (inout Stim) -> Void) {
        act { var s = $0.stim; change(&s); $0.setStim(s) }
    }

    // MARK: frames

    func testParserResyncsAndReadsRegisters() {
        var p = WitParser()
        let a = WitBLE.frame([1, -2, 3, 4, 5, 6, 7, 8, -9])
        XCTAssertEqual(p.feed(a), [.motion([1, -2, 3, 4, 5, 6, 7, 8, -9])])
        XCTAssertEqual(p.feed([0, 9] + a + a).count, 2)
        XCTAssertEqual(p.skipped, 2)
        XCTAssertEqual(p.feed(Array(a[..<7])), [])
        XCTAssertEqual(p.feed(Array(a[7...])).count, 1, "a frame split over two packets")
        XCTAssertEqual(p.feed(Array(a[..<7])), [])
        XCTAssertEqual(p.feed(a).count, 1, "the rest of the first frame was lost")
        let reply: [UInt8] = [0x55, 0x71, 0x64, 0, 0x7E, 0x01] + [UInt8](repeating: 0, count: 14)
        XCTAssertEqual(p.feed(reply), [.registers(start: 0x64, [382, 0, 0, 0, 0, 0, 0, 0])])
        XCTAssertEqual(WitBLE.batteryPercent(382), 60)
        XCTAssertEqual(WitBLE.batteryPercent(840), 100)
    }

    func testRateAndGap() {
        use(.quiet)
        run(3)
        XCTAssertEqual(engine.sensors[1]!.rate(now: now), 100, accuracy: 4)
        XCTAssertEqual(engine.sensors[1]!.gaps, 0)
        now += 500_000_000
        run(1)
        // the simulator catches up on what it missed: one gap, no lost sample
        XCTAssertEqual(engine.sensors[1]!.gaps, 1)
        now += 2_000_000_000
        XCTAssertEqual(engine.sensors[1]!.rate(now: now), 0, "a silent sensor has no rate")
        XCTAssertNil(engine.live(node: 1))
    }

    // MARK: timed protocols

    func testRestSessionToReport() throws {
        use(.pdRest)
        try engine.start(ProtocolSpec.named("rest_only")!, meta("default", drop: [6]))
        run(31)
        XCTAssertTrue(engine.runner!.done)
        let live = engine.runs[0].metrics.first { $0.site == "R wrist" }!.tremor!
        XCTAssertEqual(live.gyroPeak.freq, 5, accuracy: 0.05)
        XCTAssertEqual(live.gyroRmsDps, 60 / 2.0.squareRoot(), accuracy: 1.5)
        XCTAssertFalse(engine.runs[0].metrics.first { $0.site == "L wrist" }!.tremor!.present)
        let dir = engine.stop()!
        XCTAssertNil(engine.recording)
        let r = try TimedResult(StoredSession(dir: dir))
        XCTAssertEqual(r.runs[0].metrics.count, 5, "the unused sensor is not stored")
        XCTAssertEqual(r.runs[0].metrics[1].tremor!.gyroRmsDps, live.gyroRmsDps, accuracy: 1e-9)
        let html = try String(contentsOf: writeReport(dir), encoding: .utf8)
        XCTAssertTrue(html.contains("5.00"))
        XCTAssertTrue(try String(contentsOf: dir.appendingPathComponent("metrics.csv"), encoding: .utf8)
            .contains("gyro_peak_hz"))
        XCTAssertEqual(StoredSession.list(root).count, 1)
    }

    func testRepeatSkipAndReject() throws {
        use(.tapping)
        try engine.start(ProtocolSpec.named("tapping")!, meta("tapping"))
        run(5)
        engine.act(ProtocolRunner.self) { $0.rejectCurrent(repeating: true) }
        run(6)
        engine.act(ProtocolRunner.self) { $0.skip() }
        run(15.5)
        XCTAssertEqual(engine.runs.map(\.task.name), ["tapping_right", "tapping_right", "tapping_left"])
        XCTAssertEqual(engine.runs.map(\.rejected), [true, false, false])
        XCTAssertEqual(engine.runs[1].metrics.filter { $0.tapping != nil }.map(\.site), ["R index"])
        XCTAssertEqual(engine.runs[1].metrics[1].tapping!.freqHz, 3, accuracy: 0.05)
        engine.setRun(3, rejected: true)
        let r = try TimedResult(StoredSession(dir: engine.stop()!))
        XCTAssertEqual(r.runs.map(\.rejected), [true, false, true])
        XCTAssertEqual(r.runs[1].metrics[1].tapping!.count, engine.runs[1].metrics[1].tapping!.count)
    }

    func testFreeRun() throws {
        use(.pdRest)
        try engine.start(ProtocolSpec.named("free_run")!, meta("default"))
        run(12)
        engine.act(ProtocolRunner.self) { $0.marker() }
        XCTAssertFalse(engine.runner!.done)
        let r = try TimedResult(StoredSession(dir: engine.stop()!))
        XCTAssertEqual(r.runs[0].metrics[1].tremor!.gyroPeak.freq, 5, accuracy: 0.05)
        XCTAssertEqual(r.events.filter { $0.kind == "marker" }.count, 1)
    }

    // MARK: intraoperative

    func startIntraop() throws -> String {
        use(.intraopPD)
        var b = ProtocolSpec.named("intraop_pd")!
        b.intraop!.washout_min_s = 10
        for i in b.tasks.indices { b.tasks[i].duration_s = 8 }
        try engine.startIntraop(b, side: .right, target: "STN", meta("intraop"))
        return b.coreTask.name
    }

    func testIntraopRecoversPlantedReduction() throws {
        let core = try startIntraop()
        set { $0.amplitude = 1 }
        XCTAssertFalse(engine.intraop!.stim.on, "no stimulation before insertion")
        act { $0.beginTrial(core) }
        XCTAssertTrue(engine.intraop!.running)
        set { $0.amplitude = 1 }
        XCTAssertFalse(engine.intraop!.stim.on, "settings are fixed during a trial")
        run(8.2)
        XCTAssertFalse(engine.intraop!.running, "the trial ends by itself")
        act { $0.setStage(.postLead) }
        XCTAssertEqual(engine.reference(task: core)?.trial, 1)
        act { $0.beginTrial(core) }
        run(8.2)
        XCTAssertEqual(engine.reference(task: core)?.trial, 2)
        for a in [1.0, 2, 3] {
            set { $0.amplitude = a }
            XCTAssertEqual(engine.intraop!.stage, .stimulation)
            act { $0.beginTrial(core) }
            run(8.2)
            let t = engine.trials.last!
            XCTAssertEqual(t.status, "ok")
            XCTAssertEqual(t.reductionPct, 100 * (1 - 1 / (1 + pow(a / 1.5, 3))), accuracy: 5)
        }
        act { $0.addSideEffect("dysarthria", persistent: false) }
        XCTAssertEqual(engine.doses[0].sideEffectThreshold, 3)
        XCTAssertEqual(engine.doses[0].thresholds.map(\.amplitude), [2, 3])

        act { $0.startWashout() }
        XCTAssertEqual(engine.intraop!.stage, .washout)
        XCTAssertGreaterThan(engine.intraop!.washoutLeft, 9)
        act { $0.beginTrial(core) }
        run(8.2)
        XCTAssertEqual(engine.trials.last!.flags, ["washout incomplete"])
        XCTAssertEqual(engine.reference(task: core)?.trial, 2, "not a reference")
        set { $0.track = "medial" }
        XCTAssertNil(engine.reference(task: core), "a new track needs its own reference")

        let live = engine.trials
        let r = try IntraopResult(StoredSession(dir: engine.stop()!))!
        XCTAssertEqual(r.trials.map(\.status), live.map(\.status))
        for (a, b) in zip(r.trials, live) where b.reductionPct.isFinite {
            XCTAssertEqual(a.reductionPct, b.reductionPct, accuracy: 1e-6)
        }
        XCTAssertEqual(r.insertion.first!.reductionPct, 30, accuracy: 5)
        let html = try String(contentsOf: writeReport(engine.lastSession!), encoding: .utf8)
        XCTAssertTrue(html.contains("dysarthria"))
    }

    func testMovingContactsLogsStimulationOff() throws {
        _ = try startIntraop()
        act { $0.setStage(.stimulation) }
        set { $0.amplitude = 2 }
        set { $0.cathode = "1" }
        XCTAssertFalse(engine.intraop!.stim.on)
        set { $0.cathode = "2"; $0.amplitude = 1.5 }
        XCTAssertEqual(engine.intraop!.stim.amplitude, 1.5)
        set { $0.amplitude = 99 }
        XCTAssertEqual(engine.intraop!.stim.amplitude, maxAmplitude)
    }

    func testRejectRestoreAndCorrect() throws {
        let core = try startIntraop()
        act { $0.setStage(.postLead) }
        act { $0.beginTrial(core) }
        run(8.2)
        act { $0.setLastTrial(rejected: true) }
        XCTAssertNil(engine.reference(task: core))
        act { $0.setLastTrial(rejected: false) }
        XCTAssertNotNil(engine.reference(task: core))
        set { $0.amplitude = 2 }
        act { $0.beginTrial(core) }
        run(3)
        act { $0.addSideEffect("capsular", persistent: true) }
        run(6)
        act { r in
            var s = r.stim
            s.amplitude = 2.5
            r.updateTrial(2, score: Score(scale: "FTM", item: "rest", value: 1), stim: s)
        }
        XCTAssertEqual(engine.trials[1].stim.amplitude, 2.5)
        XCTAssertEqual(engine.effects[0].stim.amplitude, 2.5, "effects follow the correction")
        act { $0.undoSideEffect() }
        XCTAssertTrue(engine.effects.isEmpty)
    }

    /// The files must be readable while the session is still open.
    func testCrashKeepsSettingsAndData() throws {
        let core = try startIntraop()
        act { $0.beginTrial(core) }
        run(8.2)
        let s = try StoredSession(dir: engine.recording!.dir)
        XCTAssertEqual(s.meta.ended, "")
        let r = try IntraopResult(s)!
        XCTAssertEqual(r.trials.count, 1)
        XCTAssertTrue(r.trials[0].metrics!.ok)
    }

    func testStartProblems() {
        func p(_ map: [String: String], _ side: Side?, patient: String = "P1") -> String? {
            Engine.problem(patient: patient, map: map, side: side, intraop: true)
        }
        XCTAssertNil(p(["1": "R hand", "2": unusedSite], .right))
        XCTAssertNotNil(p(["1": "R hand"], .left))
        XCTAssertNotNil(p(["1": "R hand"], nil))
        XCTAssertNotNil(p(["1": "R hand", "2": "R hand"], .right))
        XCTAssertNotNil(p(["1": "R hand"], .right, patient: "John Smith"))
        XCTAssertNotNil(p([:], .right))
    }
}
