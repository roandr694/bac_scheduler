import Foundation

@MainActor
final class PlannerStore: ObservableObject {
    @Published var planTitle = "Default Night"
    @Published var profile: UserProfile
    @Published var phases: [Phase]
    @Published var customDrinks: [DrinkType]
    @Published var constraints: PlannerConstraints
    @Published var taperGoal: TaperGoal
    @Published var anchors: [Anchor]
    @Published var quality: CalculationQuality

    @Published var analysis: TerminalAnalysis
    @Published var currentResult: OptimizationResult?
    @Published var savedPlans: [SavedPlan]
    @Published var savedResults: [OptimizationResult]
    @Published var currentPlanId: UUID?

    @Published var isCalculating = false
    @Published var calculationProgress = 0.0
    @Published var errorMessage: String?

    private var optimizationTask: Task<Void, Never>?
    private var calculationTask: Task<OptimizationResult, Error>?
    private var progressTask: Task<Void, Never>?

    init() {
        let library = LocalLibraryStore.load()
        let initial = library.plans.first?.snapshot ?? Defaults.defaultSnapshot()
        planTitle = library.plans.first?.title ?? "Default Night"
        currentPlanId = library.plans.first?.id
        profile = initial.profile
        phases = initial.phases
        customDrinks = Self.mergeCustomDrinks(library.customDrinks, initial.customDrinks)
        constraints = initial.constraints
        taperGoal = initial.taperGoal
        anchors = initial.anchors
        quality = initial.quality
        savedPlans = library.plans
        savedResults = library.results
        analysis = NightCurveEngine.analyze(snapshot: initial)
    }

    var allDrinks: [DrinkType] {
        Defaults.builtInDrinks + customDrinks
    }

    var currentSnapshot: PlannerSnapshot {
        PlannerSnapshot(
            profile: profile,
            phases: phases,
            customDrinks: customDrinks,
            constraints: constraints,
            taperGoal: taperGoal,
            anchors: anchors,
            quality: quality
        )
    }

    var currentFingerprint: String {
        currentSnapshot.fingerprint()
    }

    var currentResultIsStale: Bool {
        guard let currentResult else { return false }
        return currentResult.inputFingerprint != currentFingerprint
    }

    var issues: [PlannerIssue] {
        NightCurveEngine.validate(snapshot: currentSnapshot)
    }

    var blockingIssues: [PlannerIssue] {
        issues.filter {
            if case .curveAboveLimit = $0 { return false }
            return true
        }
    }

    var totalDurationHr: Double {
        phases.reduce(0) { $0 + $1.duration }
    }

    var tEndHr: Double {
        analysis.effectiveTEndHr
    }

    func markSetupChanged() {
        normalizePhaseMenus()
        refreshAnalysis()
    }

    func markCurveChanged() {
        anchors.sort { $0.t < $1.t }
        refreshAnalysis()
    }

    func resetCurveFromTimeline() {
        anchors = NightCurveEngine.regenerateAnchors(
            profile: profile,
            phases: phases,
            constraints: constraints
        )
        refreshAnalysis()
    }

    func useSuggestedCurve() {
        guard let suggested = analysis.suggestedAnchors else { return }
        anchors = suggested
        refreshAnalysis()
    }

    func buildPlan() {
        guard blockingIssues.isEmpty else {
            errorMessage = blockingIssues.map(\.message).joined(separator: "\n")
            return
        }

        cancelBuild()
        let snapshot = currentSnapshot
        let title = planTitle
        let progressBox = CalculationProgressBox()
        isCalculating = true
        calculationProgress = 0
        errorMessage = nil

        let calculation = Task.detached(priority: .userInitiated) {
            try NightCurveEngine.optimize(snapshot: snapshot) { value in
                Task {
                    await progressBox.set(value)
                }
            }
        }
        calculationTask = calculation

        progressTask?.cancel()
        progressTask = Task {
            while !Task.isCancelled {
                calculationProgress = await progressBox.get()
                try? await Task.sleep(nanoseconds: 120_000_000)
            }
        }

        optimizationTask = Task {
            do {
                var result = try await calculation.value
                guard !Task.isCancelled else { return }
                result.title = title.isEmpty ? result.title : title
                currentResult = result
                refreshAnalysis()
                isCalculating = false
                calculationProgress = 1
            } catch is CancellationError {
                guard !Task.isCancelled else { return }
                isCalculating = false
            } catch {
                guard !Task.isCancelled else { return }
                errorMessage = error.localizedDescription
                isCalculating = false
            }
            progressTask?.cancel()
            progressTask = nil
            calculationTask = nil
            optimizationTask = nil
        }
    }

    func cancelBuild() {
        optimizationTask?.cancel()
        calculationTask?.cancel()
        progressTask?.cancel()
        optimizationTask = nil
        calculationTask = nil
        progressTask = nil
        isCalculating = false
    }

    func saveCurrentPlan() {
        let plan = SavedPlan(
            id: currentPlanId ?? UUID(),
            title: planTitle.isEmpty ? "Untitled Plan" : planTitle,
            updatedAt: Date(),
            snapshot: currentSnapshot
        )

        if let index = savedPlans.firstIndex(where: { $0.id == plan.id }) {
            savedPlans[index] = plan
        } else {
            savedPlans.insert(plan, at: 0)
        }
        currentPlanId = plan.id
        persistLibrary()
    }

    func saveAsNewPlan() {
        currentPlanId = nil
        saveCurrentPlan()
    }

    func loadPlan(_ plan: SavedPlan) {
        apply(snapshot: plan.snapshot)
        planTitle = plan.title
        currentPlanId = plan.id
        currentResult = nil
    }

    func deletePlan(_ plan: SavedPlan) {
        savedPlans.removeAll { $0.id == plan.id }
        if currentPlanId == plan.id {
            currentPlanId = nil
        }
        persistLibrary()
    }

    func saveCurrentResult() {
        guard var result = currentResult else { return }
        result.title = planTitle.isEmpty ? result.title : planTitle
        if let index = savedResults.firstIndex(where: { $0.id == result.id }) {
            savedResults[index] = result
        } else {
            savedResults.insert(result, at: 0)
        }
        persistLibrary()
    }

    func openSavedResult(_ result: OptimizationResult) {
        apply(snapshot: result.snapshot)
        planTitle = result.title
        currentResult = result
        currentPlanId = nil
    }

    func useResultAsEditablePlan(_ result: OptimizationResult) {
        apply(snapshot: result.snapshot)
        planTitle = result.title
        currentResult = result
        currentPlanId = nil
    }

    func deleteResult(_ result: OptimizationResult) {
        savedResults.removeAll { $0.id == result.id }
        if currentResult?.id == result.id {
            currentResult = nil
        }
        persistLibrary()
    }

    func addCustomDrink(name: String, abv: Double, volumeMl: Double, sipMinutes: Double, ka: Double, carbonation: Double) {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            errorMessage = "Drink name is required."
            return
        }
        let drink = DrinkType(
            key: "custom-\(UUID().uuidString)",
            name: trimmed,
            abv: abv,
            volumeMl: volumeMl,
            kaBaseHr: ka,
            carbonationFactor: carbonation,
            naturalSipMin: sipMinutes,
            isBuiltIn: false
        )
        customDrinks.append(drink)
        markSetupChanged()
        persistLibrary()
    }

    func deleteCustomDrink(_ drink: DrinkType) {
        customDrinks.removeAll { $0.key == drink.key }
        for index in phases.indices {
            phases[index].menu.removeAll { $0 == drink.key }
        }
        markSetupChanged()
        persistLibrary()
    }

    private func apply(snapshot: PlannerSnapshot) {
        cancelBuild()
        profile = snapshot.profile
        phases = snapshot.phases
        customDrinks = Self.mergeCustomDrinks(customDrinks, snapshot.customDrinks)
        constraints = snapshot.constraints
        taperGoal = snapshot.taperGoal
        anchors = snapshot.anchors
        quality = snapshot.quality
        refreshAnalysis()
    }

    private func refreshAnalysis() {
        analysis = NightCurveEngine.analyze(snapshot: currentSnapshot)
    }

    private func normalizePhaseMenus() {
        let validKeys = Set(allDrinks.map(\.key))
        for index in phases.indices {
            if phases[index].mode == .noDrinks {
                phases[index].menu = []
            } else {
                phases[index].menu = phases[index].menu.filter { validKeys.contains($0) }
            }
        }
    }

    private func persistLibrary() {
        do {
            try LocalLibraryStore.save(LibraryState(plans: savedPlans, results: savedResults, customDrinks: customDrinks))
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private static func mergeCustomDrinks(_ first: [DrinkType], _ second: [DrinkType]) -> [DrinkType] {
        var output: [DrinkType] = []
        var seen = Set<String>()
        for drink in first + second where !seen.contains(drink.key) {
            output.append(drink)
            seen.insert(drink.key)
        }
        return output
    }
}

private actor CalculationProgressBox {
    private var value = 0.0

    func set(_ value: Double) {
        self.value = value
    }

    func get() -> Double {
        value
    }
}
