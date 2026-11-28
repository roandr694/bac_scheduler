import XCTest
@testable import NightCurve

final class NightCurveTests: XCTestCase {
    func testProfileBiologyMatchesReferenceValues() {
        let subject = NightCurveEngine.buildSubject(Defaults.profile)

        XCTAssertEqual(subject.widmarkR, 0.726624, accuracy: 0.0005)
        XCTAssertEqual(subject.vmaxGPerHr, 8.625, accuracy: 0.001)
        XCTAssertEqual(subject.firstPassFraction, 0.12, accuracy: 0.0001)
    }

    func testMealBufferMatchesReferenceValue() {
        let subject = NightCurveEngine.buildSubject(Defaults.profile)
        let buffer = NightCurveEngine.initialFoodBuffer(profile: Defaults.profile, subject: subject)

        XCTAssertEqual(buffer, 0.201897, accuracy: 0.0005)
    }

    func testDrinkMathUsesUSStandardDrink() {
        let beer = Defaults.builtInDrinks.first { $0.key == "beer" }

        XCTAssertEqual(beer?.gramsAlcohol ?? 0, 14.00475, accuracy: 0.0001)
        XCTAssertEqual(beer?.standardDrinks ?? 0, 1.00034, accuracy: 0.0001)
    }

    func testCurveOnlyAnalysisDoesNotEnforceTerminalGoal() {
        let snapshot = Defaults.defaultSnapshot()
        let analysis = NightCurveEngine.analyze(snapshot: snapshot)

        XCTAssertEqual(analysis.terminalGoal, .curveOnly)
        XCTAssertNil(analysis.terminalTarget)
        XCTAssertFalse(analysis.terminalEnforcedIfOptimized)
    }

    func testFingerprintChangesWhenInputsChange() {
        var first = Defaults.defaultSnapshot()
        var second = first
        second.anchors[1].bac += 0.005

        XCTAssertNotEqual(first.fingerprint(), second.fingerprint())
        first.anchors[1].bac += 0.005
        XCTAssertEqual(first.fingerprint(), second.fingerprint())
    }

    func testShortPoursConserveMassAcrossSampleBoundaries() {
        let params = SubjectParams(vd: [50], vmax: [0], km: [0.12], firstPass: [0], foodGain: [0], foodRate: [0])
        for start in [0.0, 7.5, 25.0] {
            let events = EventArrays(start: [start / 3600], end: [(start + 30) / 3600],
                                     rate: [14.0 * 120.0], ka: [0])
            let integrator = EnsembleIntegrator(events: events, params: params)
            var y = integrator.makeInitialState(initialFood: 0)
            integrator.step(0, &y, 1.0 / 60)
            XCTAssertEqual(y[0], 14, accuracy: 1e-10)
        }
    }

    func testIndividualServingCannotCrossIntoDryPhase() throws {
        var plan = Defaults.defaultSnapshot()
        plan.quality = .quick
        plan.phases = [
            Phase(id: UUID(), name: "A", duration: 0.25, mode: .individualServings, style: .relaxed, menu: ["beer"]),
            Phase(id: UUID(), name: "B", duration: 0.5, mode: .noDrinks, style: .relaxed, menu: [])
        ]
        let result = try NightCurveEngine.optimize(snapshot: plan)
        XCTAssertTrue(result.schedule.isEmpty)
        XCTAssertEqual(result.diagnostics.pPeak, 0)
    }

    func testQuickOptimizerProducesResultOnDevice() throws {
        var snapshot = Defaults.defaultSnapshot()
        snapshot.quality = .quick
        snapshot.phases = [
            Phase(id: UUID(), name: "Short", duration: 0.5, mode: .sipOverPhase, style: .relaxed, menu: ["beer", "wine"])
        ]
        snapshot.constraints.afterNightPreviewHr = 0.5
        snapshot.anchors = [
            Anchor(t: 0, bac: 0, label: "start", weight: nil),
            Anchor(t: 0.25, bac: 0.02, label: "mid", weight: nil),
            Anchor(t: 1.0, bac: 0.01, label: "end", weight: nil)
        ]

        let result = try NightCurveEngine.optimize(snapshot: snapshot)

        XCTAssertEqual(result.inputFingerprint, snapshot.fingerprint())
        XCTAssertFalse(result.trajectory.t.isEmpty)
        XCTAssertEqual(result.target.t.count, result.target.bac.count)
    }
}
