import Foundation

enum NightCurveError: LocalizedError {
    case invalidPlan(String)
    case cancelled

    var errorDescription: String? {
        switch self {
        case .invalidPlan(let message): return message
        case .cancelled: return "Calculation cancelled."
        }
    }
}

enum NightCurveEngine {
    static let suggestionTolerance = 0.002

    static func buildSubject(_ profile: UserProfile) -> SubjectBiology {
        let tbw: Double
        switch profile.sex {
        case .male:
            tbw = 2.447 - 0.09516 * profile.ageYears + 0.1074 * profile.heightCm + 0.3362 * profile.weightKg
        case .female:
            tbw = -2.097 + 0.1069 * profile.heightCm + 0.2466 * profile.weightKg
        }

        let widmarkR = tbw / (profile.weightKg * 0.806)
        var vmax = profile.sex == .male ? 7.5 : 6.5
        vmax *= pow(profile.weightKg / 75.0, 0.7)
        vmax *= profile.tolerance.vmaxMultiplier
        if profile.ageYears > 40 {
            vmax *= max(0.70, 1.0 - 0.01 * (profile.ageYears - 40))
        }

        var firstPass = profile.sex == .male ? 0.12 : 0.04
        if profile.mealSize == .none {
            firstPass *= 0.3
        }

        return SubjectBiology(
            weightKg: profile.weightKg,
            widmarkR: widmarkR,
            vmaxGPerHr: vmax,
            kmGPerL: 0.12,
            foodSlowingGain: 1.8,
            foodEmptyingRate: 0.8 * profile.mealComposition.emptyingMultiplier,
            firstPassFraction: firstPass
        )
    }

    static func initialFoodBuffer(profile: UserProfile, subject: SubjectBiology) -> Double {
        profile.mealSize.foodBuffer * exp(-subject.foodEmptyingRate * profile.hoursSinceMeal)
    }

    static func analyze(snapshot: PlannerSnapshot) -> TerminalAnalysis {
        let subject = buildSubject(snapshot.profile)
        let anchors = sortedAnchors(snapshot.anchors)
        let activeEnd = totalDuration(snapshot.phases)
        let activeEndBac = bacAt(anchors: anchors, t: activeEnd)
        let maxDrawnBac = anchors.map(\.bac).max() ?? 0
        let terminalTarget = snapshot.taperGoal.target
        var warnings: [String] = []
        var suggestedAnchors: [Anchor]?
        var estimatedDecayHr: Double?
        let terminalWindowHr: Double
        let effectiveTEndHr: Double
        let terminalEnforced: Bool
        let feasibility: FeasibilitySummary

        if let terminalTarget {
            let decay = timeToThreshold(subject: subject, bacStart: activeEndBac, bacTarget: terminalTarget)
            estimatedDecayHr = decay.isFinite ? decay : nil
            let neededWindow = decay > 0 ? decay + 0.5 : snapshot.constraints.afterNightPreviewHr
            terminalWindowHr = max(
                snapshot.constraints.afterNightPreviewHr,
                min(snapshot.constraints.maxTaperWindowHr, neededWindow)
            )
            effectiveTEndHr = activeEnd + terminalWindowHr
            let currentEndBac = bacAt(anchors: anchors, t: effectiveTEndHr)

            if neededWindow > snapshot.constraints.maxTaperWindowHr {
                warnings.append("This taper appears to need more time than the current view shows.")
            }
            if currentEndBac > terminalTarget + suggestionTolerance {
                warnings.append("Your curve stays higher than this taper goal by the end of the shown window. You can keep it, or use the suggested taper.")
                suggestedAnchors = suggestedTaperAnchors(
                    anchors: anchors,
                    activeEndHr: activeEnd,
                    effectiveTEndHr: effectiveTEndHr,
                    terminalTarget: terminalTarget,
                    bacUpperLimit: snapshot.constraints.bacUpperLimit
                )
            }

            terminalEnforced = currentEndBac <= terminalTarget + suggestionTolerance
            let maxPlateau = maxSustainablePlateau(subject: subject, terminalTarget: terminalTarget, terminalWindowHr: terminalWindowHr)
            let drinkingDuration = activeDrinkingDuration(snapshot.phases)
            let maxPeak = maxSafePeak(
                subject: subject,
                terminalTarget: terminalTarget,
                terminalWindowHr: terminalWindowHr,
                totalDurationHr: drinkingDuration
            )
            let drinkBudget = estimateMaxGrams(subject: subject, totalDurationHr: drinkingDuration, targetBac: min(maxDrawnBac, snapshot.constraints.bacUpperLimit)) / 14.0
            feasibility = FeasibilitySummary(
                maxDrawnBac: maxDrawnBac,
                currentBacAtActiveEnd: activeEndBac,
                currentBacAtEffectiveEnd: currentEndBac,
                maxPlateau: maxPlateau,
                maxPeak: maxPeak,
                drinksBudget: drinkBudget
            )
        } else {
            terminalWindowHr = snapshot.constraints.afterNightPreviewHr
            effectiveTEndHr = activeEnd + terminalWindowHr
            let currentEndBac = bacAt(anchors: anchors, t: effectiveTEndHr)
            terminalEnforced = false
            feasibility = FeasibilitySummary(
                maxDrawnBac: maxDrawnBac,
                currentBacAtActiveEnd: activeEndBac,
                currentBacAtEffectiveEnd: currentEndBac,
                maxPlateau: nil,
                maxPeak: nil,
                drinksBudget: nil
            )
        }

        return TerminalAnalysis(
            terminalGoal: snapshot.taperGoal,
            terminalTarget: terminalTarget,
            terminalWindowHr: terminalWindowHr,
            effectiveTEndHr: effectiveTEndHr,
            activeEndHr: activeEnd,
            estimatedDecayHr: estimatedDecayHr,
            terminalEnforcedIfOptimized: terminalEnforced,
            feasibility: feasibility,
            warnings: warnings,
            suggestedAnchors: suggestedAnchors
        )
    }

    static func regenerateAnchors(
        profile: UserProfile,
        phases: [Phase],
        constraints: PlannerConstraints
    ) -> [Anchor] {
        let subject = buildSubject(profile)
        let reportMaxPlateau = maxSustainablePlateau(
            subject: subject,
            terminalTarget: 0.05,
            terminalWindowHr: constraints.afterNightPreviewHr
        )
        let peakBac = min(0.06, max(0.03, reportMaxPlateau * 0.9))
        let finalBac = max(0.02, peakBac * 0.5)
        return defaultAnchors(
            phases: phases,
            passiveWindowHr: constraints.afterNightPreviewHr,
            peakBac: peakBac,
            finalBac: finalBac
        )
    }

    static func optimize(
        snapshot: PlannerSnapshot,
        progress: @escaping @Sendable (Double) -> Void = { _ in }
    ) async throws -> OptimizationResult {
        let issues = validate(snapshot: snapshot)
        if let firstBlocking = issues.first(where: {
            if case .curveAboveLimit = $0 { return false }
            return true
        }) {
            throw NightCurveError.invalidPlan(firstBlocking.message)
        }

        let analysis = analyze(snapshot: snapshot)
        let settings = snapshot.quality.settings
        let catalog = snapshot.drinkCatalog()
        let slots = try buildSlotSpecs(
            phases: snapshot.phases,
            catalog: catalog,
            slotMinutes: settings.slotMinutes
        )
        guard !slots.isEmpty else {
            throw NightCurveError.invalidPlan("The night timeline does not produce any calculation slots.")
        }

        let subject = buildSubject(snapshot.profile)
        var searchRng = SeededGenerator(seed: 42)
        let searchParams = sampleSubjectParams(subject: subject, samples: searchSampleCount(for: snapshot.quality), rng: &searchRng)
        var verificationRng = SeededGenerator(seed: 43)
        let verificationParams = sampleSubjectParams(subject: subject, samples: settings.samples, rng: &verificationRng)
        var optimizerRng = SeededGenerator(seed: 44)
        let initialFood = initialFoodBuffer(profile: snapshot.profile, subject: subject)
        let terminalEnforced = analysis.terminalEnforcedIfOptimized
        let terminalTarget = terminalEnforced ? analysis.terminalTarget : nil
        let target = targetFromAnchors(snapshot.anchors, bacCap: snapshot.constraints.bacUpperLimit * 0.95)
        let wasClamped = snapshot.anchors.contains { $0.bac > snapshot.constraints.bacUpperLimit * 0.95 }
        let encoding = encode(slots: slots)
        let seedCandidates = warmStartCandidates(
            lower: encoding.lower,
            upper: encoding.upper,
            slots: slots,
            target: target,
            k: encoding.k,
            varsPerSlot: encoding.varsPerSlot
        )
        var mean = seedCandidates.first ?? zip(encoding.lower, encoding.upper).map { 0.5 * ($0 + $1) }
        var std = initialStandardDeviation(lower: encoding.lower, upper: encoding.upper, varsPerSlot: encoding.varsPerSlot, k: encoding.k)
        var bestX = mean
        var bestFitness = Double.infinity
        var stagnantIterations = 0
        var candidateArchive: [(Double, [Double])] = []

        func recordCandidate(fitness: Double, x: [Double]) {
            candidateArchive.append((fitness, x))
            let maxArchiveSize = max(32, settings.population * 4)
            if candidateArchive.count > maxArchiveSize {
                candidateArchive.sort { $0.0 < $1.0 }
                candidateArchive.removeLast(candidateArchive.count - maxArchiveSize)
            }
        }

        for iteration in 0..<settings.iterations {
            try Task.checkCancellation()
            var generation: [(Double, [Double], Diagnostics)] = []
            let previousBest = bestFitness

            for member in 0..<settings.population {
                try Task.checkCancellation()
                let candidate: [Double]
                if member == 0 {
                    candidate = bestX
                } else if member == 1 {
                    candidate = mean
                } else if iteration == 0 && member - 2 < seedCandidates.count {
                    candidate = seedCandidates[member - 2]
                } else if stagnantIterations >= 5 && member % 5 == 0 {
                    candidate = sampleCandidate(around: bestX, std: std.map { max($0, 0.35) }, lower: encoding.lower, upper: encoding.upper, rng: &optimizerRng)
                } else {
                    candidate = sampleCandidate(around: mean, std: std, lower: encoding.lower, upper: encoding.upper, rng: &optimizerRng)
                }

                let schedule = decodeSchedule(
                    candidate,
                    slots: slots,
                    k: encoding.k,
                    varsPerSlot: encoding.varsPerSlot
                )
                let fitness = computeFitness(
                    schedule: schedule,
                    params: searchParams,
                    initialFood: initialFood,
                    target: target,
                    tEnd: analysis.activeEndHr + analysis.terminalWindowHr,
                    safetyCeiling: snapshot.constraints.bacUpperLimit,
                    terminalTarget: terminalTarget,
                    terminalEnforced: terminalEnforced
                )
                generation.append((fitness.diagnostics.fitness, candidate, fitness.diagnostics))
                recordCandidate(fitness: fitness.diagnostics.fitness, x: candidate)
                if fitness.diagnostics.fitness < bestFitness {
                    bestFitness = fitness.diagnostics.fitness
                    bestX = candidate
                }
            }

            generation.sort { $0.0 < $1.0 }
            let eliteCount = max(4, min(settings.population / 3, generation.count))
            let eliteStats = weightedEliteStats(elites: Array(generation.prefix(eliteCount)), dimension: mean.count)
            let smoothing = iteration < settings.iterations / 3 ? 0.72 : 0.55
            let cooling = iteration < settings.iterations / 2 ? 0.98 : 0.94
            for index in mean.indices {
                mean[index] = clamp(
                    (1.0 - smoothing) * mean[index] + smoothing * eliteStats.mean[index],
                    encoding.lower[index],
                    encoding.upper[index]
                )
                let range = encoding.upper[index] - encoding.lower[index]
                let minStd = max(range * 0.012, index % encoding.varsPerSlot == 0 ? 0.12 : 0.025)
                let maxStd = max(range * 0.45, minStd)
                let updated = ((1.0 - smoothing) * std[index] + smoothing * eliteStats.std[index]) * cooling
                std[index] = min(max(updated, minStd), maxStd)
            }

            if bestFitness < previousBest - 1e-8 {
                stagnantIterations = 0
            } else {
                stagnantIterations += 1
            }
            progress(Double(iteration + 1) / Double(settings.iterations))
        }

        let refined = refineCandidate(
            bestX,
            slots: slots,
            encoding: encoding,
            params: searchParams,
            initialFood: initialFood,
            target: target,
            tEnd: analysis.activeEndHr + analysis.terminalWindowHr,
            safetyCeiling: snapshot.constraints.bacUpperLimit,
            terminalTarget: terminalTarget,
            terminalEnforced: terminalEnforced,
            passes: refinementPasses(for: snapshot.quality)
        )
        if refined.diagnostics.fitness < bestFitness {
            bestX = refined.x
            bestFitness = refined.diagnostics.fitness
        }
        recordCandidate(fitness: refined.diagnostics.fitness, x: refined.x)

        candidateArchive.sort { $0.0 < $1.0 }
        let verificationCandidates = [bestX, refined.x] + seedCandidates + candidateArchive.prefix(24).map(\.1)
        let verified = selectBestCandidate(
            candidates: verificationCandidates,
            slots: slots,
            encoding: encoding,
            params: verificationParams,
            initialFood: initialFood,
            target: target,
            tEnd: analysis.activeEndHr + analysis.terminalWindowHr,
            safetyCeiling: snapshot.constraints.bacUpperLimit,
            terminalTarget: terminalTarget,
            terminalEnforced: terminalEnforced
        )
        bestX = verified.x

        let bestSchedule = decodeSchedule(bestX, slots: slots, k: encoding.k, varsPerSlot: encoding.varsPerSlot)
        let simulation = simulateSchedule(
            schedule: bestSchedule,
            params: verificationParams,
            initialFood: initialFood,
            tEnd: analysis.activeEndHr + analysis.terminalWindowHr,
            dt: 1.0 / 60.0
        )
        let trajectory = summarizeTrajectory(simulation: simulation)
        let downsampledTrajectory = downsample(trajectory: trajectory, maxCount: 300)
        let downsampledTarget = downsample(target: target, maxCount: 300)
        let diagnostics = verified.diagnostics

        let resultTitle = "NightCurve \(DateFormatter.localizedString(from: Date(), dateStyle: .short, timeStyle: .short))"
        return OptimizationResult(
            id: UUID(),
            title: resultTitle,
            createdAt: Date(),
            inputFingerprint: snapshot.fingerprint(),
            snapshot: snapshot,
            trajectory: downsampledTrajectory,
            target: downsampledTarget,
            schedule: bestSchedule.events.map { $0.publicEvent() },
            diagnostics: diagnostics,
            terminalAnalysis: analysis,
            wasClamped: wasClamped
        )
    }

    static func validate(snapshot: PlannerSnapshot) -> [PlannerIssue] {
        var issues: [PlannerIssue] = []
        if snapshot.profile.weightKg < 35 || snapshot.profile.weightKg > 220 {
            issues.append(.invalidProfile("Weight should be between 35 kg and 220 kg."))
        }
        if snapshot.profile.heightCm < 120 || snapshot.profile.heightCm > 230 {
            issues.append(.invalidProfile("Height should be between 120 cm and 230 cm."))
        }
        if snapshot.profile.ageYears < 18 || snapshot.profile.ageYears > 100 {
            issues.append(.invalidProfile("Age should be between 18 and 100."))
        }
        if snapshot.phases.isEmpty {
            issues.append(.noPhases)
        }
        let catalog = snapshot.drinkCatalog()
        for phase in snapshot.phases where phase.mode != .noDrinks {
            let validMenu = phase.menu.filter { catalog[$0] != nil }
            if validMenu.isEmpty {
                issues.append(.emptyDrinkMenu(phase.name))
            }
        }
        if snapshot.anchors.contains(where: { $0.bac > snapshot.constraints.bacUpperLimit + 1e-9 }) {
            issues.append(.curveAboveLimit)
        }
        return issues
    }
}

private struct SubjectParams {
    var vd: [Double]
    var vmax: [Double]
    var km: [Double]
    var firstPass: [Double]
    var foodGain: [Double]
    var foodRate: [Double]
}

private struct TargetData {
    var t: [Double]
    var bac: [Double]
    var weight: [Double]

    func sample(_ query: Double) -> (Double, Double) {
        (interpolate(x: t, y: bac, query: query), interpolate(x: t, y: weight, query: query))
    }
}

private struct SlotSpec {
    var tStart: Double
    var tEnd: Double
    var phaseName: String
    var mode: PhaseMode
    var menu: [DrinkType]
    var style: PhaseStyle
}

private struct InternalEvent {
    var tStart: Double
    var durationHr: Double
    var drink: DrinkType
    var grams: Double

    var tEnd: Double { tStart + durationHr }

    func publicEvent() -> ScheduleEvent {
        let servings = grams / drink.gramsAlcohol
        let std = grams / 14.0
        let minutes = durationHr * 60.0
        let durationText = minutes < 1.0 ? "instant" : "\(Int(round(minutes))) min"
        return ScheduleEvent(
            id: UUID(),
            tStart: tStart,
            durationHr: durationHr,
            drinkKey: drink.key,
            drinkName: drink.name,
            grams: grams,
            stdDrinks: std,
            servings: servings,
            description: String(format: "%.2fx %@ (%.1f std) over %@", servings, drink.name, std, durationText)
        )
    }
}

private struct InternalSchedule {
    var events: [InternalEvent] = []

    var totalStdDrinks: Double {
        events.reduce(0) { $0 + $1.grams } / 14.0
    }
}

private struct SimulationOutput {
    var t: [Double]
    var bacByTime: [[Double]]
}

private struct FitnessOutput {
    var diagnostics: Diagnostics
}

private struct Encoding {
    var lower: [Double]
    var upper: [Double]
    var k: Int
    var varsPerSlot: Int
}

private struct SeededGenerator {
    private var state: UInt64
    private var cachedNormal: Double?

    init(seed: UInt64) {
        state = seed
    }

    mutating func nextUInt64() -> UInt64 {
        state &+= 0x9e3779b97f4a7c15
        var z = state
        z = (z ^ (z >> 30)) &* 0xbf58476d1ce4e5b9
        z = (z ^ (z >> 27)) &* 0x94d049bb133111eb
        return z ^ (z >> 31)
    }

    mutating func uniform() -> Double {
        let value = nextUInt64() >> 11
        return Double(value) / Double(1 << 53)
    }

    mutating func normal() -> Double {
        if let cachedNormal {
            self.cachedNormal = nil
            return cachedNormal
        }
        let u1 = max(uniform(), 1e-12)
        let u2 = uniform()
        let radius = sqrt(-2.0 * log(u1))
        let theta = 2.0 * Double.pi * u2
        cachedNormal = radius * sin(theta)
        return radius * cos(theta)
    }

    mutating func logNormal(sigma: Double) -> Double {
        exp(sigma * normal())
    }
}

private func totalDuration(_ phases: [Phase]) -> Double {
    phases.reduce(0) { $0 + $1.duration }
}

private func activeDrinkingDuration(_ phases: [Phase]) -> Double {
    phases.reduce(0) { $0 + ($1.mode == .noDrinks ? 0 : $1.duration) }
}

private func sortedAnchors(_ anchors: [Anchor]) -> [Anchor] {
    anchors.sorted { $0.t < $1.t }
}

private func bacAt(anchors: [Anchor], t: Double) -> Double {
    interpolate(x: anchors.map(\.t), y: anchors.map(\.bac), query: t)
}

private func interpolate(x: [Double], y: [Double], query: Double) -> Double {
    guard !x.isEmpty, x.count == y.count else { return 0 }
    if query <= x[0] { return y[0] }
    if query >= x[x.count - 1] { return y[y.count - 1] }
    var low = 0
    var high = x.count - 1
    while high - low > 1 {
        let mid = (low + high) / 2
        if x[mid] <= query {
            low = mid
        } else {
            high = mid
        }
    }
    let span = max(x[high] - x[low], 1e-9)
    let frac = (query - x[low]) / span
    return y[low] + frac * (y[high] - y[low])
}

private func eliminationRateBacPerHr(subject: SubjectBiology, bacPercent: Double) -> Double {
    let concentration = bacPercent * 10.0
    let elim = subject.vmaxGPerHr * concentration / (subject.kmGPerL + concentration)
    return elim / subject.vdL / 10.0
}

private func timeToThreshold(subject: SubjectBiology, bacStart: Double, bacTarget: Double, dt: Double = 1.0 / 60.0) -> Double {
    if bacStart <= bacTarget + 1e-9 { return 0 }
    var bac = bacStart
    var t = 0.0
    for _ in 0..<Int(48.0 / dt) {
        bac -= eliminationRateBacPerHr(subject: subject, bacPercent: bac) * dt
        t += dt
        if bac <= bacTarget { return t }
    }
    return .infinity
}

private func maxSustainablePlateau(subject: SubjectBiology, terminalTarget: Double, terminalWindowHr: Double) -> Double {
    var lo = terminalTarget
    var hi = 0.50
    for _ in 0..<30 {
        let mid = 0.5 * (lo + hi)
        if timeToThreshold(subject: subject, bacStart: mid, bacTarget: terminalTarget) <= terminalWindowHr {
            lo = mid
        } else {
            hi = mid
        }
    }
    return lo
}

private func maxSafePeak(subject: SubjectBiology, terminalTarget: Double, terminalWindowHr: Double, totalDurationHr: Double) -> Double {
    let remainingActive = totalDurationHr * 0.6
    return maxSustainablePlateau(
        subject: subject,
        terminalTarget: terminalTarget,
        terminalWindowHr: remainingActive + terminalWindowHr
    )
}

private func estimateMaxGrams(subject: SubjectBiology, totalDurationHr: Double, targetBac: Double) -> Double {
    let concentration = targetBac * 10.0
    let elim = subject.vmaxGPerHr * concentration / (subject.kmGPerL + concentration)
    let inputNeeded = elim / max(1.0 - subject.firstPassFraction, 0.1)
    return inputNeeded * totalDurationHr
}

private func suggestedTaperAnchors(
    anchors: [Anchor],
    activeEndHr: Double,
    effectiveTEndHr: Double,
    terminalTarget: Double,
    bacUpperLimit: Double
) -> [Anchor] {
    let activeBac = min(bacAt(anchors: anchors, t: activeEndHr), bacUpperLimit * 0.95)
    var kept: [Anchor] = []
    var addedActive = false
    for var anchor in anchors {
        if anchor.t < activeEndHr - 1e-6 {
            kept.append(anchor)
        } else if abs(anchor.t - activeEndHr) <= 1e-6 {
            anchor.bac = activeBac
            anchor.label = anchor.label ?? "night end"
            kept.append(anchor)
            addedActive = true
        }
    }
    if !addedActive {
        kept.append(Anchor(t: activeEndHr, bac: activeBac, label: "night end", weight: nil))
    }
    kept.append(Anchor(t: effectiveTEndHr, bac: terminalTarget, label: "suggested taper", weight: nil))
    return dedupe(kept)
}

private func defaultAnchors(phases: [Phase], passiveWindowHr: Double, peakBac: Double, finalBac: Double) -> [Anchor] {
    let activeTotal = max(activeDrinkingDuration(phases), 1.0)
    func arc(_ rawFraction: Double) -> Double {
        let fraction = min(max(rawFraction, 0), 1)
        if fraction < 0.5 {
            return peakBac * (0.2 + 0.8 * (fraction / 0.5))
        }
        return peakBac * (1.0 - 0.3 * ((fraction - 0.5) / 0.5))
    }

    var anchors = [Anchor(t: 0, bac: 0, label: "start", weight: nil)]
    var time = 0.0
    var activeElapsed = 0.0
    for phase in phases {
        if time > 0.01 {
            anchors.append(Anchor(t: time, bac: arc(activeElapsed / activeTotal), label: "\(phase.name) start", weight: nil))
        }
        if phase.mode != .noDrinks && phase.duration > 0.75 {
            anchors.append(Anchor(
                t: time + phase.duration / 2.0,
                bac: arc((activeElapsed + phase.duration / 2.0) / activeTotal),
                label: "\(phase.name) mid",
                weight: nil
            ))
        }
        time += phase.duration
        if phase.mode != .noDrinks {
            activeElapsed += phase.duration
        }
    }
    anchors.append(Anchor(t: time, bac: max(finalBac, peakBac * 0.5), label: "night end", weight: nil))
    anchors.append(Anchor(t: time + passiveWindowHr, bac: finalBac, label: "after-night end", weight: nil))
    return dedupe(anchors)
}

private func dedupe(_ anchors: [Anchor]) -> [Anchor] {
    var output: [Anchor] = []
    var seen = Set<Int>()
    for anchor in anchors.sorted(by: { $0.t < $1.t }) {
        let key = Int(round(anchor.t * 1000))
        if seen.contains(key) {
            output[output.count - 1] = anchor
        } else {
            output.append(anchor)
            seen.insert(key)
        }
    }
    return output
}

private func sampleSubjectParams(subject: SubjectBiology, samples: Int, rng: inout SeededGenerator) -> SubjectParams {
    var vd: [Double] = []
    var vmax: [Double] = []
    var firstPass: [Double] = []
    var foodRate: [Double] = []
    var foodGain: [Double] = []

    for _ in 0..<samples {
        vd.append(subject.vdL * rng.logNormal(sigma: 0.08))
        vmax.append(subject.vmaxGPerHr * rng.logNormal(sigma: 0.20))
        firstPass.append(min(max(subject.firstPassFraction * rng.logNormal(sigma: 0.25), 0), 0.35))
        foodRate.append(subject.foodEmptyingRate * rng.logNormal(sigma: 0.15))
        foodGain.append(subject.foodSlowingGain * rng.logNormal(sigma: 0.20))
    }

    return SubjectParams(
        vd: vd,
        vmax: vmax,
        km: Array(repeating: subject.kmGPerL, count: samples),
        firstPass: firstPass,
        foodGain: foodGain,
        foodRate: foodRate
    )
}

private func targetFromAnchors(_ anchors: [Anchor], bacCap: Double? = nil, dt: Double = 1.0 / 60.0) -> TargetData {
    let ordered = sortedAnchors(anchors)
    guard let first = ordered.first, let last = ordered.last else {
        return TargetData(t: [0], bac: [0], weight: [1])
    }
    var t: [Double] = []
    var value = first.t
    while value <= last.t + 1e-9 {
        t.append(value)
        value += dt
    }
    let anchorTimes = ordered.map(\.t)
    let anchorBac = ordered.map { min($0.bac, bacCap ?? $0.bac) }
    let anchorWeight = ordered.map { $0.weight ?? 1.0 }
    return TargetData(
        t: t,
        bac: t.map { interpolate(x: anchorTimes, y: anchorBac, query: $0) },
        weight: t.map { interpolate(x: anchorTimes, y: anchorWeight, query: $0) }
    )
}

private func buildSlotSpecs(phases: [Phase], catalog: [String: DrinkType], slotMinutes: Double) throws -> [SlotSpec] {
    var slots: [SlotSpec] = []
    let dt = slotMinutes / 60.0
    var cursor = 0.0
    for phase in phases {
        let duration = max(phase.duration, 0.01)
        let nSlots = max(1, Int(round(duration / dt)))
        let slotDuration = duration / Double(nSlots)
        let menu = phase.mode == .noDrinks ? [] : phase.menu.compactMap { catalog[$0] }
        if phase.mode != .noDrinks && menu.isEmpty {
            throw NightCurveError.invalidPlan("\(phase.name) needs at least one drink option.")
        }
        for index in 0..<nSlots {
            slots.append(SlotSpec(
                tStart: cursor + Double(index) * slotDuration,
                tEnd: cursor + Double(index + 1) * slotDuration,
                phaseName: phase.name,
                mode: phase.mode,
                menu: menu,
                style: phase.style
            ))
        }
        cursor += phase.duration
    }
    return slots
}

private func encode(slots: [SlotSpec]) -> Encoding {
    let k = max(1, slots.map { $0.menu.count }.max() ?? 1)
    let varsPerSlot = 1 + k + 2
    var lower: [Double] = []
    var upper: [Double] = []
    for _ in slots {
        lower.append(-6)
        upper.append(6)
        lower += Array(repeating: -3, count: k)
        upper += Array(repeating: 3, count: k)
        lower += [0, 0]
        upper += [1, 1]
    }
    return Encoding(lower: lower, upper: upper, k: k, varsPerSlot: varsPerSlot)
}

private func warmStartCandidates(
    lower: [Double],
    upper: [Double],
    slots: [SlotSpec],
    target: TargetData,
    k: Int,
    varsPerSlot: Int
) -> [[Double]] {
    let variants: [(lead: Double, grams: Double, duration: Double)] = [
        (0.0, 0.50, 0.45),
        (0.35, 0.58, 0.35),
        (0.70, 0.66, 0.25),
        (1.00, 0.76, 0.20),
        (0.50, 0.40, 0.70)
    ]
    var candidates = variants.map { variant in
        warmStart(
            lower: lower,
            upper: upper,
            slots: slots,
            target: target,
            k: k,
            varsPerSlot: varsPerSlot,
            leadTime: variant.lead,
            gramsNorm: variant.grams,
            durationNorm: variant.duration
        )
    }
    candidates.append(zip(lower, upper).map { 0.5 * ($0 + $1) })
    return candidates
}

private func initialStandardDeviation(lower: [Double], upper: [Double], varsPerSlot: Int, k: Int) -> [Double] {
    lower.indices.map { index in
        let range = upper[index] - lower[index]
        let slotOffset = index % varsPerSlot
        if slotOffset == 0 {
            return range * 0.30
        }
        if slotOffset >= 1 && slotOffset <= k {
            return range * 0.28
        }
        return range * 0.32
    }
}

private func sampleCandidate(
    around center: [Double],
    std: [Double],
    lower: [Double],
    upper: [Double],
    rng: inout SeededGenerator
) -> [Double] {
    center.indices.map { index in
        clamp(center[index] + std[index] * rng.normal(), lower[index], upper[index])
    }
}

private func searchSampleCount(for quality: CalculationQuality) -> Int {
    switch quality {
    case .quick:
        return 6
    case .standard:
        return 8
    case .high:
        return 12
    }
}

private func refinementPasses(for quality: CalculationQuality) -> Int {
    switch quality {
    case .quick:
        return 1
    case .standard:
        return 2
    case .high:
        return 3
    }
}

private func refineCandidate(
    _ x: [Double],
    slots: [SlotSpec],
    encoding: Encoding,
    params: SubjectParams,
    initialFood: Double,
    target: TargetData,
    tEnd: Double,
    safetyCeiling: Double,
    terminalTarget: Double?,
    terminalEnforced: Bool,
    passes: Int
) -> (x: [Double], diagnostics: Diagnostics) {
    func evaluate(_ candidate: [Double]) -> Diagnostics {
        let schedule = decodeSchedule(candidate, slots: slots, k: encoding.k, varsPerSlot: encoding.varsPerSlot)
        return computeFitness(
            schedule: schedule,
            params: params,
            initialFood: initialFood,
            target: target,
            tEnd: tEnd,
            safetyCeiling: safetyCeiling,
            terminalTarget: terminalTarget,
            terminalEnforced: terminalEnforced
        ).diagnostics
    }

    var bestX = x
    var bestDiagnostics = evaluate(bestX)
    guard passes > 0 else { return (bestX, bestDiagnostics) }

    let amountLevels = [0.0, 0.18, 0.35, 0.52, 0.70, 0.88, 1.0]
    let durationLevels = [0.0, 0.20, 0.40, 0.60, 0.80]

    for _ in 0..<passes {
        var improvedInPass = false

        for slotIndex in slots.indices {
            let slot = slots[slotIndex]
            guard slot.mode != .noDrinks else { continue }
            let base = slotIndex * encoding.varsPerSlot
            var trials: [[Double]] = []

            var fireOn = bestX
            fireOn[base] = 6.0
            trials.append(fireOn)

            var fireOff = bestX
            fireOff[base] = -6.0
            trials.append(fireOff)

            for drinkIndex in 0..<slot.menu.count {
                var trial = bestX
                trial[base] = max(trial[base], 2.0)
                for offset in 0..<encoding.k {
                    trial[base + 1 + offset] = offset == drinkIndex ? 3.0 : -3.0
                }
                trials.append(trial)
            }

            if slot.mode == .sipOverPhase {
                for amount in amountLevels {
                    var trial = bestX
                    trial[base] = max(trial[base], 2.0)
                    trial[base + 1 + encoding.k] = amount
                    trials.append(trial)
                }

                for duration in durationLevels {
                    var trial = bestX
                    trial[base] = max(trial[base], 2.0)
                    trial[base + 2 + encoding.k] = duration
                    trials.append(trial)
                }

                for amount in [0.18, 0.52, 0.88, 1.0] {
                    for duration in [0.0, 0.20, 0.60, 0.80] {
                        var trial = bestX
                        trial[base] = max(trial[base], 2.0)
                        trial[base + 1 + encoding.k] = amount
                        trial[base + 2 + encoding.k] = duration
                        trials.append(trial)
                    }
                }
            }

            for trial in trials {
                let diagnostics = evaluate(trial)
                if diagnostics.fitness < bestDiagnostics.fitness - 1e-8 {
                    bestX = trial
                    bestDiagnostics = diagnostics
                    improvedInPass = true
                }
            }
        }

        let drinkingSlots = slots.indices.filter { slots[$0].mode != .noDrinks }
        for source in drinkingSlots.reversed() {
            let sourceBase = source * encoding.varsPerSlot
            guard sigmoid(bestX[sourceBase]) >= 0.5 else { continue }

            for destination in drinkingSlots where destination < source {
                guard slots[destination].tStart < slots[source].tStart - 0.25 else { continue }
                let destinationBase = destination * encoding.varsPerSlot
                var trial = bestX
                for offset in 0..<encoding.varsPerSlot {
                    trial[destinationBase + offset] = bestX[sourceBase + offset]
                }
                trial[destinationBase] = max(trial[destinationBase], 2.0)
                trial[sourceBase] = -6.0

                let diagnostics = evaluate(trial)
                if diagnostics.fitness < bestDiagnostics.fitness - 1e-8 {
                    bestX = trial
                    bestDiagnostics = diagnostics
                    improvedInPass = true
                }
            }
        }

        if !improvedInPass {
            break
        }
    }

    return (bestX, bestDiagnostics)
}

private func selectBestCandidate(
    candidates: [[Double]],
    slots: [SlotSpec],
    encoding: Encoding,
    params: SubjectParams,
    initialFood: Double,
    target: TargetData,
    tEnd: Double,
    safetyCeiling: Double,
    terminalTarget: Double?,
    terminalEnforced: Bool
) -> (x: [Double], diagnostics: Diagnostics) {
    var seen = Set<String>()
    var bestX = candidates.first ?? []
    var bestDiagnostics: Diagnostics?

    for candidate in candidates where !candidate.isEmpty {
        let signature = candidate.prefix(24).map { String(format: "%.3f", $0) }.joined(separator: ",")
        if seen.contains(signature) { continue }
        seen.insert(signature)

        let schedule = decodeSchedule(candidate, slots: slots, k: encoding.k, varsPerSlot: encoding.varsPerSlot)
        let diagnostics = computeFitness(
            schedule: schedule,
            params: params,
            initialFood: initialFood,
            target: target,
            tEnd: tEnd,
            safetyCeiling: safetyCeiling,
            terminalTarget: terminalTarget,
            terminalEnforced: terminalEnforced
        ).diagnostics

        if bestDiagnostics == nil || diagnostics.fitness < bestDiagnostics!.fitness {
            bestX = candidate
            bestDiagnostics = diagnostics
        }
    }

    if let bestDiagnostics {
        return (bestX, bestDiagnostics)
    }

    let fallback = computeFitness(
        schedule: InternalSchedule(),
        params: params,
        initialFood: initialFood,
        target: target,
        tEnd: tEnd,
        safetyCeiling: safetyCeiling,
        terminalTarget: terminalTarget,
        terminalEnforced: terminalEnforced
    ).diagnostics
    return (bestX, fallback)
}

private func weightedEliteStats(elites: [(Double, [Double], Diagnostics)], dimension: Int) -> (mean: [Double], std: [Double]) {
    guard !elites.isEmpty else {
        return (Array(repeating: 0.0, count: dimension), Array(repeating: 1.0, count: dimension))
    }

    let weightSum = Double(elites.count * (elites.count + 1)) / 2.0
    var mean = Array(repeating: 0.0, count: dimension)
    for (rank, elite) in elites.enumerated() {
        let weight = Double(elites.count - rank) / weightSum
        for index in 0..<dimension {
            mean[index] += elite.1[index] * weight
        }
    }

    var variance = Array(repeating: 0.0, count: dimension)
    for (rank, elite) in elites.enumerated() {
        let weight = Double(elites.count - rank) / weightSum
        for index in 0..<dimension {
            let diff = elite.1[index] - mean[index]
            variance[index] += weight * diff * diff
        }
    }

    return (mean, variance.map { sqrt(max($0, 1e-8)) })
}

private func warmStart(
    lower: [Double],
    upper: [Double],
    slots: [SlotSpec],
    target: TargetData,
    k: Int,
    varsPerSlot: Int,
    leadTime: Double = 0,
    gramsNorm: Double = 0.5,
    durationNorm: Double = 0.5
) -> [Double] {
    var x = zip(lower, upper).map { 0.5 * ($0 + $1) }
    let targetPeak = target.bac.max() ?? 0
    for index in slots.indices {
        let base = index * varsPerSlot
        if slots[index].mode == .noDrinks {
            x[base] = -6.0
            continue
        }
        let mid = 0.5 * (slots[index].tStart + slots[index].tEnd)
        let targetHere = target.sample(mid + leadTime).0
        let fraction = targetPeak > 1e-6 ? targetHere / targetPeak : 0
        x[base] = -2.25 + 4.5 * fraction
        x[base + 1 + k] = gramsNorm
        x[base + 2 + k] = durationNorm
    }
    return x
}

private let durationBucketsHr = [
    1.0 / 120.0,
    3.0 / 60.0,
    10.0 / 60.0,
    25.0 / 60.0,
    50.0 / 60.0
]

private func decodeSchedule(_ x: [Double], slots: [SlotSpec], k: Int, varsPerSlot: Int) -> InternalSchedule {
    var schedule = InternalSchedule()
    var lastEnd = -Double.infinity

    for index in slots.indices {
        let slot = slots[index]
        if slot.mode == .noDrinks { continue }
        let base = index * varsPerSlot
        let fire = sigmoid(x[base])
        if fire < 0.5 { continue }
        guard !slot.menu.isEmpty else { continue }

        let logits = Array(x[(base + 1)..<(base + 1 + min(k, slot.menu.count))])
        let drinkIndex = logits.enumerated().max(by: { $0.element < $1.element })?.offset ?? 0
        let drink = slot.menu[min(drinkIndex, slot.menu.count - 1)]
        let gramsNorm = x[base + 1 + k]
        let durationNorm = x[base + 2 + k]
        let bucketIndex = min(max(Int(durationNorm * Double(durationBucketsHr.count)), 0), durationBucketsHr.count - 1)
        var duration = durationBucketsHr[bucketIndex]
        let grams: Double

        if slot.mode == .individualServings {
            grams = drink.gramsAlcohol
            let styleMultiplier = slot.style == .fast ? 0.33 : 1.0
            duration = max(drink.naturalSipMin / 60.0 * styleMultiplier, 1.0 / 120.0)
        } else {
            let minGrams = 0.3 * drink.gramsAlcohol
            let maxGrams = 2.0 * drink.gramsAlcohol
            grams = minGrams + gramsNorm * (maxGrams - minGrams)
        }

        if slot.tStart < lastEnd - 1e-9 { continue }
        if slot.tStart + duration > slot.tEnd + 1e-9 && slot.mode == .sipOverPhase {
            duration = slot.tEnd - slot.tStart
            if duration < 1.0 / 3600.0 { continue }
        }

        let event = InternalEvent(tStart: slot.tStart, durationHr: duration, drink: drink, grams: grams)
        schedule.events.append(event)
        lastEnd = event.tEnd
    }

    schedule.events.sort { $0.tStart < $1.tStart }
    return schedule
}

private func sigmoid(_ value: Double) -> Double {
    1.0 / (1.0 + exp(-value))
}

private func clamp(_ value: Double, _ lower: Double, _ upper: Double) -> Double {
    min(max(value, lower), upper)
}

private func simulateSchedule(
    schedule: InternalSchedule,
    params: SubjectParams,
    initialFood: Double,
    tEnd: Double,
    dt: Double
) -> SimulationOutput {
    let eventCount = schedule.events.count
    let sampleCount = params.vd.count
    var y = Array(repeating: Array(repeating: 0.0, count: eventCount + 2), count: sampleCount)
    for sample in 0..<sampleCount {
        y[sample][eventCount + 1] = initialFood
    }

    var tValues = [0.0]
    var bacByTime = [bacValues(y: y, eventCount: eventCount, vd: params.vd)]
    var time = 0.0
    while time < tEnd - 1e-9 {
        let step = min(dt, tEnd - time)
        y = rk4Step(time: time, y: y, dt: step, params: params, events: schedule.events)
        time += step
        tValues.append(time)
        bacByTime.append(bacValues(y: y, eventCount: eventCount, vd: params.vd))
    }
    return SimulationOutput(t: tValues, bacByTime: bacByTime)
}

private func bacValues(y: [[Double]], eventCount: Int, vd: [Double]) -> [Double] {
    y.indices.map { sample in max(y[sample][eventCount], 0) / vd[sample] / 10.0 }
}

private func rk4Step(
    time: Double,
    y: [[Double]],
    dt: Double,
    params: SubjectParams,
    events: [InternalEvent]
) -> [[Double]] {
    let k1 = rhs(time: time, y: y, params: params, events: events)
    let k2 = rhs(time: time + 0.5 * dt, y: add(y, k1, scale: 0.5 * dt), params: params, events: events)
    let k3 = rhs(time: time + 0.5 * dt, y: add(y, k2, scale: 0.5 * dt), params: params, events: events)
    let k4 = rhs(time: time + dt, y: add(y, k3, scale: dt), params: params, events: events)
    var output = y
    for sample in output.indices {
        for state in output[sample].indices {
            output[sample][state] += dt / 6.0 * (k1[sample][state] + 2 * k2[sample][state] + 2 * k3[sample][state] + k4[sample][state])
        }
    }
    return output
}

private func add(_ lhs: [[Double]], _ rhs: [[Double]], scale: Double) -> [[Double]] {
    var output = lhs
    for sample in output.indices {
        for state in output[sample].indices {
            output[sample][state] += scale * rhs[sample][state]
        }
    }
    return output
}

private func rhs(time: Double, y: [[Double]], params: SubjectParams, events: [InternalEvent]) -> [[Double]] {
    let eventCount = events.count
    var output = Array(repeating: Array(repeating: 0.0, count: eventCount + 2), count: y.count)

    for sample in y.indices {
        let blood = max(y[sample][eventCount], 0)
        let food = max(y[sample][eventCount + 1], 0)
        let concentration = blood / params.vd[sample]
        let elimination = params.vmax[sample] * concentration / (params.km[sample] + concentration)
        let kaModifier = 1.0 / (1.0 + params.foodGain[sample] * food)
        var totalAbsorbed = 0.0

        for eventIndex in 0..<eventCount {
            let event = events[eventIndex]
            let active = event.tStart <= time && time < event.tEnd
            let pour = active ? event.grams / max(event.durationHr, 1e-6) : 0.0
            let stomach = max(y[sample][eventIndex], 0)
            let absorbed = event.drink.kaHr * kaModifier * stomach
            output[sample][eventIndex] = pour - absorbed
            totalAbsorbed += absorbed
        }

        output[sample][eventCount] = totalAbsorbed * (1.0 - params.firstPass[sample]) - elimination
        output[sample][eventCount + 1] = -params.foodRate[sample] * food
    }

    return output
}

private func computeFitness(
    schedule: InternalSchedule,
    params: SubjectParams,
    initialFood: Double,
    target: TargetData,
    tEnd: Double,
    safetyCeiling: Double,
    terminalTarget: Double?,
    terminalEnforced: Bool
) -> FitnessOutput {
    let eventCount = schedule.events.count
    let sampleCount = params.vd.count
    var y = Array(repeating: Array(repeating: 0.0, count: eventCount + 2), count: sampleCount)
    for sample in 0..<sampleCount {
        y[sample][eventCount + 1] = initialFood
    }

    var time = 0.0
    var bac = bacValues(y: y, eventCount: eventCount, vd: params.vd)
    var p50 = percentile(bac, 50)
    var p90 = percentile(bac, 90)
    var pPeak = p90
    var pFinal = p90
    var targetSample = target.sample(time)
    var previousErr = targetSample.1 * pow((p50 - targetSample.0) * 100.0, 2)
    var previousP50 = p50
    var trackingErr = 0.0
    var smoothnessAccumulator = 0.0
    let dt = 1.0 / 60.0

    while time < tEnd - 1e-9 {
        let step = min(dt, tEnd - time)
        y = rk4Step(time: time, y: y, dt: step, params: params, events: schedule.events)
        time += step

        bac = bacValues(y: y, eventCount: eventCount, vd: params.vd)
        p50 = percentile(bac, 50)
        p90 = percentile(bac, 90)
        pPeak = max(pPeak, p90)
        pFinal = p90

        targetSample = target.sample(time)
        let err = targetSample.1 * pow((p50 - targetSample.0) * 100.0, 2)
        trackingErr += 0.5 * (previousErr + err) * step
        smoothnessAccumulator += abs(p50 - previousP50) * 100.0
        previousErr = err
        previousP50 = p50
    }

    let peakExcess = max(0, pPeak - safetyCeiling)
    let peakViolation = 100_000.0 * pow(peakExcess * 100.0, 2)
    let terminalExcess = terminalEnforced ? max(0, pFinal - (terminalTarget ?? pFinal)) : 0
    let terminalViolation = 100_000.0 * pow(terminalExcess * 100.0, 2)
    let drinksPenalty = 0.1 * Double(schedule.events.count)
    let smoothness = smoothnessAccumulator * 0.05
    let fitness = trackingErr + peakViolation + terminalViolation + drinksPenalty + smoothness
    let diagnostics = Diagnostics(
        nDrinks: schedule.events.count,
        totalStdDrinks: schedule.totalStdDrinks,
        pPeak: pPeak,
        pFinal: pFinal,
        trackingErr: trackingErr,
        fitness: fitness,
        terminalViolation: terminalViolation,
        safetyOkPeak: pPeak <= safetyCeiling + 1e-6,
        terminalGoalMet: terminalTarget.map { pFinal <= $0 + 1e-6 },
        terminalTarget: terminalTarget,
        terminalEnforced: terminalEnforced,
        taperLabel: terminalTarget == nil ? TaperGoal.curveOnly.label : (terminalEnforced ? "Applied" : "Advisory")
    )
    return FitnessOutput(diagnostics: diagnostics)
}

private func summarizeTrajectory(simulation: SimulationOutput) -> Trajectory {
    Trajectory(
        t: simulation.t,
        bacP10: simulation.bacByTime.map { percentile($0, 10) },
        bacP50: simulation.bacByTime.map { percentile($0, 50) },
        bacP90: simulation.bacByTime.map { percentile($0, 90) }
    )
}

private func percentile(_ values: [Double], _ p: Double) -> Double {
    guard !values.isEmpty else { return 0 }
    let sorted = values.sorted()
    if sorted.count == 1 { return sorted[0] }
    let position = (p / 100.0) * Double(sorted.count - 1)
    let low = Int(floor(position))
    let high = Int(ceil(position))
    if low == high { return sorted[low] }
    let fraction = position - Double(low)
    return sorted[low] + fraction * (sorted[high] - sorted[low])
}

private func trapezoid(y: [Double], x: [Double]) -> Double {
    guard y.count > 1, y.count == x.count else { return 0 }
    var total = 0.0
    for index in 1..<y.count {
        total += 0.5 * (y[index] + y[index - 1]) * (x[index] - x[index - 1])
    }
    return total
}

private func downsample(trajectory: Trajectory, maxCount: Int) -> Trajectory {
    let count = trajectory.t.count
    guard count > maxCount else { return trajectory }
    let step = max(1, count / maxCount)
    let indices = Array(stride(from: 0, to: count, by: step))
    return Trajectory(
        t: indices.map { trajectory.t[$0] },
        bacP10: indices.map { trajectory.bacP10[$0] },
        bacP50: indices.map { trajectory.bacP50[$0] },
        bacP90: indices.map { trajectory.bacP90[$0] }
    )
}

private func downsample(target: TargetData, maxCount: Int) -> TargetCurve {
    let count = target.t.count
    guard count > maxCount else {
        return TargetCurve(t: target.t, bac: target.bac, weight: target.weight)
    }
    let step = max(1, count / maxCount)
    let indices = Array(stride(from: 0, to: count, by: step))
    return TargetCurve(
        t: indices.map { target.t[$0] },
        bac: indices.map { target.bac[$0] },
        weight: indices.map { target.weight[$0] }
    )
}
