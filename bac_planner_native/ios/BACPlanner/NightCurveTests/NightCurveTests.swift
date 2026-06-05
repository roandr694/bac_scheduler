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

    func testQuickOptimizerProducesResultOnDevice() async throws {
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

        let result = try await NightCurveEngine.optimize(snapshot: snapshot)

        XCTAssertEqual(result.inputFingerprint, snapshot.fingerprint())
        XCTAssertFalse(result.trajectory.t.isEmpty)
        XCTAssertEqual(result.target.t.count, result.target.bac.count)
    }
}
