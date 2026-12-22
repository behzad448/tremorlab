import Foundation
import TremorCore

// Writes simulated sessions without a clock or a screen, for checking the files against the
// Mac version:  swift run tremor-sim <folder>
let root = URL(fileURLWithPath: CommandLine.arguments.dropFirst().first ?? "sim-sessions")
var now: Int64 = 5_000_000_000

func run(_ engine: Engine, _ sim: Simulator, _ seconds: Double) {
    for _ in 0..<Int((seconds / 0.03).rounded()) {  // one radio burst every 30 ms
        now += 30_000_000
        engine.tick()
        let t = Double(now) / 1e9
        for node in 1...sim.scenario.nodes {
            for (i, f) in sim.frames(node: node, until: t).enumerated() {
                engine.ingest(node: node, f, ns: now + Int64(node * 400_000 + i * 50_000))
            }
        }
    }
}

func meta(_ patient: String, _ sim: Simulator, _ sites: [String]) -> SessionMeta {
    var m = SessionMeta(patient: patient, protocol: "")
    m.port = "sim:\(sim.scenario.rawValue)"
    for i in 1...sim.scenario.nodes { m.sensor_map["\(i)"] = sites[i - 1] }
    return m
}

do {
    let sim = Simulator(.intraopPD), engine = Engine(root: root, clock: { now })
    engine.onStim = { sim.follow($0, $1) }
    run(engine, sim, 2)
    let battery = ProtocolSpec.named("intraop_pd")!, core = battery.coreTask.name
    try engine.startIntraop(
        battery, side: .right, target: "STN", meta("SIM-PD", sim, siteTemplates["intraop"]!))
    func act(_ f: (IntraopRunner) -> Void) { engine.act(IntraopRunner.self, f) }
    act { $0.beginTrial(core) }
    run(engine, sim, 22)
    act { $0.setStage(.postLead) }
    act { $0.beginTrial(core) }
    run(engine, sim, 22)
    for amplitude in [0.5, 1, 1.5, 2, 2.5, 3] {
        act { var s = $0.stim; s.amplitude = amplitude; $0.setStim(s) }
        act { $0.beginTrial(core) }
        run(engine, sim, 22)
    }
    act { $0.addSideEffect("dysarthria", persistent: true) }
    act { $0.startWashout() }
    run(engine, sim, 121)
    act { $0.beginTrial(core) }
    run(engine, sim, 22)
    act { $0.setLastTrial(rejected: true) }
    try print(writeReport(engine.stop()!).path)
}

for (scenario, name, template) in [
    (Simulator.Scenario.pdRest, "rest_only", "default"), (.tapping, "tapping", "tapping"),
] {
    let sim = Simulator(scenario), engine = Engine(root: root, clock: { now })
    run(engine, sim, 2)
    try engine.start(
        ProtocolSpec.named(name)!,
        meta("SIM-\(name.uppercased())", sim, siteTemplates[template]!))
    while engine.runner?.done == false { run(engine, sim, 0.3) }
    try print(writeReport(engine.stop()!).path)
}
