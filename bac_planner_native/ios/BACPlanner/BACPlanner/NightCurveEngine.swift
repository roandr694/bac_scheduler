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
                maxPlateau: drinkingDuration > 0 ? min(maxPlateau, snapshot.constraints.bacUpperLimit) : 0,
                maxPeak: drinkingDuration > 0 ? min(maxPeak, snapshot.constraints.bacUpperLimit) : 0,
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
        let cap = constraints.bacUpperLimit * 0.95
        let peakBac = activeDrinkingDuration(phases) > 0 ? min(cap, 0.06, max(0.03, reportMaxPlateau * 0.9)) : 0
        let finalBac = min(peakBac, max(0.02, peakBac * 0.5))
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
    ) throws -> OptimizationResult {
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
        // Fixed seeds keep repeated runs reproducible within each quality preset.
        var searchRng = SeededGenerator(seed: 42)
        let searchParams = sampleSubjectParams(subject: subject, samples: searchSampleCount(for: snapshot.quality), rng: &searchRng)
        var selectionRng = SeededGenerator(seed: 43)
        let selectionParams = sampleSubjectParams(subject: subject, samples: settings.samples, rng: &selectionRng)
        var optimizerRng = SeededGenerator(seed: 44)
        let initialFood = initialFoodBuffer(profile: snapshot.profile, subject: subject)
        let terminalEnforced = analysis.terminalEnforcedIfOptimized
        let terminalTarget = analysis.terminalTarget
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

        // Polish the most promising distinct candidates with local coordinate
        // search. Refining several archive leaders (not just the CEM incumbent)
        // makes the final result reliable: whatever good region any warm start or
        // generation discovered gets driven to its local optimum before we choose.
        candidateArchive.sort { $0.0 < $1.0 }
        // Refine a diverse set: the incumbent, the best distinct archive leaders,
        // and the warm starts (which spread across different drink-timing basins
        // the converged archive may have dropped). Polishing several basins is
        // what makes the final choice robust rather than luck-of-one-trajectory.
        let refineSeeds = dedupedCandidates(
            [bestX] + candidateArchive.map(\.1) + seedCandidates,
            limit: refineLeaderCount(for: snapshot.quality)
        )
        var refinedCandidates: [[Double]] = []
        for seed in refineSeeds {
            try Task.checkCancellation()
            let refined = try refineCandidate(
                seed,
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
            refinedCandidates.append(refined.x)
            if refined.diagnostics.fitness < bestFitness {
                bestX = refined.x
                bestFitness = refined.diagnostics.fitness
            }
        }

        // Final pick and the displayed trajectory both use the larger selection
        // ensemble, so what we show is exactly what we chose.
        let verificationCandidates = [bestX] + refinedCandidates + seedCandidates + candidateArchive.prefix(24).map(\.1)
        let verified = try selectBestCandidate(
            candidates: verificationCandidates,
            slots: slots,
            encoding: encoding,
            params: selectionParams,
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
            params: selectionParams,
            initialFood: initialFood,
            tEnd: analysis.activeEndHr + analysis.terminalWindowHr,
            dt: 1.0 / 60.0
        )
        let trajectory = summarizeTrajectory(simulation: simulation)
        let targetCurve = TargetCurve(t: target.t, bac: target.bac, weight: target.weight)
        let diagnostics = verified.diagnostics

        let resultTitle = "NightCurve \(DateFormatter.localizedString(from: Date(), dateStyle: .short, timeStyle: .short))"
        return OptimizationResult(
            id: UUID(),
            title: resultTitle,
            createdAt: Date(),
            inputFingerprint: snapshot.fingerprint(),
            snapshot: snapshot,
            trajectory: trajectory,
            target: targetCurve,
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
        let c = snapshot.constraints
        if !(0.01...0.30).contains(c.bacUpperLimit) || !(0.5...8).contains(c.afterNightPreviewHr)
            || c.maxTaperWindowHr < c.afterNightPreviewHr || c.maxTaperWindowHr > 16 {
            issues.append(.invalidProfile("Check the BAC limit and after-night windows."))
        }
        if !(0...12).contains(snapshot.profile.hoursSinceMeal) {
            issues.append(.invalidProfile("Hours since meal should be between 0 and 12."))
        }
        if snapshot.phases.contains(where: { $0.duration <= 0 || $0.duration > 12 }) {
            issues.append(.invalidProfile("Each phase must last more than zero and at most 12 hours."))
        }
        if snapshot.anchors.isEmpty || snapshot.anchors.contains(where: {
            $0.t < 0 || $0.bac < 0 || ($0.weight ?? 1) < 0
        }) {
            issues.append(.invalidProfile("Supply a target curve with nonnegative times, values and weights."))
        }
        let drinks = snapshot.allDrinks()
        let keys = Set(drinks.map(\.key))
        if keys.count != drinks.count || snapshot.customDrinks.contains(where: {
            $0.abv <= 0 || $0.abv > 0.95 || $0.volumeMl <= 0 || $0.volumeMl > 2000
            || $0.kaBaseHr <= 0 || $0.kaBaseHr > 10 || $0.carbonationFactor <= 0
            || $0.carbonationFactor > 3 || $0.naturalSipMin <= 0 || $0.naturalSipMin > 240
        }) {
            issues.append(.invalidProfile("Check custom drink keys, strength, volume and timing."))
        }
        for phase in snapshot.phases where phase.mode != .noDrinks {
            if phase.menu.isEmpty || !phase.menu.allSatisfy(keys.contains) {
                issues.append(.emptyDrinkMenu(phase.name))
            }
        }
        if snapshot.anchors.contains(where: { $0.bac > snapshot.constraints.bacUpperLimit + 1e-9 }) {
            issues.append(.curveAboveLimit)
        }
        return issues
    }
}

struct SubjectParams {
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
    var phaseEnd: Double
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

private func timeToThreshold(subject: SubjectBiology, bacStart: Double, bacTarget: Double) -> Double {
    if bacStart <= bacTarget { return 0 }
    guard bacTarget > 0 else { return .infinity }
    return subject.vdL / subject.vmaxGPerHr
        * (10 * (bacStart - bacTarget) + subject.kmGPerL * log(bacStart / bacTarget))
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
    var seen = Set<Double>()
    for anchor in anchors.sorted(by: { $0.t < $1.t }) {
        let key = (anchor.t * 1000).rounded()
        if seen.contains(key) {
            output[output.count - 1] = anchor
        } else {
            output.append(anchor)
            seen.insert(key)
        }
    }
    return output
}

/// Inverse standard-normal CDF (Acklam's rational approximation, ~1e-9 accuracy).
private func inverseNormalCDF(_ p: Double) -> Double {
    let pp = min(max(p, 1e-12), 1 - 1e-12)
    let a: [Double] = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
                        1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    let b: [Double] = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
                        6.680131188771972e+01, -1.328068155288572e+01]
    let c: [Double] = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
                       -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    let d: [Double] = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
                       3.754408661907416e+00]
    let plow = 0.02425
    let phigh = 1 - plow
    if pp < plow {
        let q = (-2 * log(pp)).squareRoot()
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) /
               ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    } else if pp <= phigh {
        let q = pp - 0.5
        let r = q*q
        return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5]) * q /
               (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)
    } else {
        let q = (-2 * log(1 - pp)).squareRoot()
        return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) /
                ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    }
}

/// One stratified standard-normal draw per equal-probability stratum, then shuffled.
/// This Latin-hypercube layout makes the ensemble cover each parameter's range
/// evenly, so percentile estimates (the p50 we track and p90 we constrain) are far
/// less noisy than independent draws for the same sample count.
private func stratifiedNormals(count: Int, rng: inout SeededGenerator) -> [Double] {
    guard count > 0 else { return [] }
    var z = [Double]()
    z.reserveCapacity(count)
    for stratum in 0..<count {
        let u = (Double(stratum) + rng.uniform()) / Double(count)
        z.append(inverseNormalCDF(u))
    }
    var index = count - 1
    while index > 0 {
        let swap = Int(rng.nextUInt64() % UInt64(index + 1))
        z.swapAt(index, swap)
        index -= 1
    }
    return z
}

private func sampleSubjectParams(subject: SubjectBiology, samples: Int, rng: inout SeededGenerator) -> SubjectParams {
    // Same log-normal marginals as before, but stratified per parameter so the
    // ensemble is a low-variance representation of the uncertainty distribution.
    let zVd = stratifiedNormals(count: samples, rng: &rng)
    let zVmax = stratifiedNormals(count: samples, rng: &rng)
    let zFirstPass = stratifiedNormals(count: samples, rng: &rng)
    let zFoodRate = stratifiedNormals(count: samples, rng: &rng)
    let zFoodGain = stratifiedNormals(count: samples, rng: &rng)

    var vd: [Double] = []; vd.reserveCapacity(samples)
    var vmax: [Double] = []; vmax.reserveCapacity(samples)
    var firstPass: [Double] = []; firstPass.reserveCapacity(samples)
    var foodRate: [Double] = []; foodRate.reserveCapacity(samples)
    var foodGain: [Double] = []; foodGain.reserveCapacity(samples)

    for i in 0..<samples {
        vd.append(subject.vdL * exp(0.08 * zVd[i]))
        vmax.append(subject.vmaxGPerHr * exp(0.20 * zVmax[i]))
        firstPass.append(min(max(subject.firstPassFraction * exp(0.25 * zFirstPass[i]), 0), 0.35))
        foodRate.append(subject.foodEmptyingRate * exp(0.15 * zFoodRate[i]))
        foodGain.append(subject.foodSlowingGain * exp(0.20 * zFoodGain[i]))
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

private func targetFromAnchors(_ anchors: [Anchor], bacCap: Double) -> TargetData {
    let ordered = sortedAnchors(anchors)
    return TargetData(t: ordered.map(\.t), bac: ordered.map { min($0.bac, bacCap) },
                      weight: ordered.map { $0.weight ?? 1.0 })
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
                phaseEnd: cursor + duration,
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

/// Size of the cheap inner-search ensemble. Stratified, so these modest counts
/// behave like much larger independent draws.
private func searchSampleCount(for quality: CalculationQuality) -> Int {
    switch quality {
    case .quick:
        return 24
    case .standard:
        return 30
    case .high:
        return 36
    }
}

private func refinementPasses(for quality: CalculationQuality) -> Int {
    switch quality {
    case .quick:
        return 2
    case .standard:
        return 3
    case .high:
        return 4
    }
}

/// How many distinct candidate basins get the full local-refinement polish.
private func refineLeaderCount(for quality: CalculationQuality) -> Int {
    switch quality {
    case .quick:
        return 3
    case .standard:
        return 4
    case .high:
        return 5
    }
}

/// Distinct candidates by their complete encoding, preserving order, capped at `limit`.
private func dedupedCandidates(_ candidates: [[Double]], limit: Int) -> [[Double]] {
    var output: [[Double]] = []
    var seen = Set<[Double]>()
    for candidate in candidates where !candidate.isEmpty {
        guard seen.insert(candidate).inserted else { continue }
        output.append(candidate)
        if output.count >= limit { break }
    }
    return output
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
) throws -> (x: [Double], diagnostics: Diagnostics) {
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
            try Task.checkCancellation()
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
            try Task.checkCancellation()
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
) throws -> (x: [Double], diagnostics: Diagnostics) {
    var seen = Set<[Double]>()
    // A zero-intake schedule is always feasible for valid nonnegative limits.
    var bestX = encoding.lower
    var bestDiagnostics = computeFitness(
        schedule: InternalSchedule(), params: params, initialFood: initialFood,
        target: target, tEnd: tEnd, safetyCeiling: safetyCeiling,
        terminalTarget: terminalTarget, terminalEnforced: terminalEnforced
    ).diagnostics

    for candidate in candidates where !candidate.isEmpty {
        try Task.checkCancellation()
        guard seen.insert(candidate).inserted else { continue }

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

        if diagnostics.safetyOkPeak && (!terminalEnforced || diagnostics.terminalGoalMet == true)
            && diagnostics.fitness < bestDiagnostics.fitness {
            bestX = candidate
            bestDiagnostics = diagnostics
        }
    }

    return (bestX, bestDiagnostics)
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
        if slot.mode == .individualServings && slot.tStart + duration > slot.phaseEnd + 1e-9 { continue }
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

// MARK: - Vectorized ensemble integrator
//
// State for the whole Monte Carlo ensemble lives in ONE contiguous buffer of
// length sampleCount * stateCount, laid out sample-major:
//     y[sample * stateCount + state]
// with state = 0..<eventCount stomach compartments, then blood, then food.
// RK4 reuses preallocated scratch buffers, so a step does no heap allocation.
// This is the same model as the old array-of-arrays code, just far faster,
// which is what lets us afford larger, less noisy ensembles.

struct EventArrays {
    var start: [Double]
    var end: [Double]
    var rate: [Double]   // grams per hour while pouring
    var ka: [Double]
    var count: Int { start.count }
}

private func eventArrays(_ schedule: InternalSchedule) -> EventArrays {
    var start = [Double](); var end = [Double](); var rate = [Double](); var ka = [Double]()
    start.reserveCapacity(schedule.events.count)
    end.reserveCapacity(schedule.events.count)
    rate.reserveCapacity(schedule.events.count)
    ka.reserveCapacity(schedule.events.count)
    for event in schedule.events {
        start.append(event.tStart)
        end.append(event.tEnd)
        rate.append(event.grams / max(event.durationHr, 1e-6))
        ka.append(event.drink.kaHr)
    }
    return EventArrays(start: start, end: end, rate: rate, ka: ka)
}

final class EnsembleIntegrator {
    let sampleCount: Int
    let eventCount: Int
    let stateCount: Int
    let events: EventArrays
    let params: SubjectParams
    private let boundaries: [Double]
    private var k1: [Double]
    private var k2: [Double]
    private var k3: [Double]
    private var k4: [Double]
    private var tmp: [Double]

    init(events: EventArrays, params: SubjectParams) {
        self.sampleCount = params.vd.count
        self.eventCount = events.count
        self.stateCount = events.count + 2
        self.events = events
        self.boundaries = Array(Set(events.start + events.end)).sorted()
        self.params = params
        let length = sampleCount * stateCount
        k1 = [Double](repeating: 0, count: length)
        k2 = [Double](repeating: 0, count: length)
        k3 = [Double](repeating: 0, count: length)
        k4 = [Double](repeating: 0, count: length)
        tmp = [Double](repeating: 0, count: length)
    }

    func makeInitialState(initialFood: Double) -> [Double] {
        var y = [Double](repeating: 0, count: sampleCount * stateCount)
        let foodIndex = eventCount + 1
        for sample in 0..<sampleCount {
            y[sample * stateCount + foodIndex] = initialFood
        }
        return y
    }

    /// BAC (percent) for every sample at the current state.
    func fillBac(_ y: [Double], into bac: inout [Double]) {
        let bloodIndex = eventCount
        for sample in 0..<sampleCount {
            bac[sample] = max(y[sample * stateCount + bloodIndex], 0) / params.vd[sample] / 10.0
        }
    }

    private func deriv(_ t: Double, _ y: [Double], _ out: inout [Double]) {
        let bloodIndex = eventCount
        let foodIndex = eventCount + 1
        y.withUnsafeBufferPointer { yp in
            out.withUnsafeMutableBufferPointer { op in
                for sample in 0..<sampleCount {
                    let base = sample * stateCount
                    let blood = max(yp[base + bloodIndex], 0)
                    let food = max(yp[base + foodIndex], 0)
                    let concentration = blood / params.vd[sample]
                    let elimination = params.vmax[sample] * concentration / (params.km[sample] + concentration)
                    let kaModifier = 1.0 / (1.0 + params.foodGain[sample] * food)
                    var totalAbsorbed = 0.0
                    for eventIndex in 0..<eventCount {
                        let active = events.start[eventIndex] <= t && t < events.end[eventIndex]
                        let pour = active ? events.rate[eventIndex] : 0.0
                        let stomach = max(yp[base + eventIndex], 0)
                        let absorbed = events.ka[eventIndex] * kaModifier * stomach
                        op[base + eventIndex] = pour - absorbed
                        totalAbsorbed += absorbed
                    }
                    op[base + bloodIndex] = totalAbsorbed * (1.0 - params.firstPass[sample]) - elimination
                    op[base + foodIndex] = -params.foodRate[sample] * food
                }
            }
        }
    }

    /// Advance `y` in place by `dt` with a single RK4 step.
    func step(_ t: Double, _ y: inout [Double], _ dt: Double) {
        let end = t + dt
        var start = t
        for boundary in boundaries where boundary > t && boundary < end {
            advance(start, boundary, &y)
            start = boundary
        }
        advance(start, end, &y)
    }

    // Between two event boundaries the intake is constant. Use a single
    // interior time for all four stages, including the right endpoint.
    private func advance(_ start: Double, _ end: Double, _ y: inout [Double]) {
        let dt = end - start
        let half = 0.5 * dt
        let midpoint = start + half
        let length = y.count
        deriv(midpoint, y, &k1)
        for i in 0..<length { tmp[i] = y[i] + half * k1[i] }
        deriv(midpoint, tmp, &k2)
        for i in 0..<length { tmp[i] = y[i] + half * k2[i] }
        deriv(midpoint, tmp, &k3)
        for i in 0..<length { tmp[i] = y[i] + dt * k3[i] }
        deriv(midpoint, tmp, &k4)
        let sixth = dt / 6.0
        for i in 0..<length { y[i] += sixth * (k1[i] + 2 * k2[i] + 2 * k3[i] + k4[i]) }
    }
}

private func simulateSchedule(
    schedule: InternalSchedule,
    params: SubjectParams,
    initialFood: Double,
    tEnd: Double,
    dt: Double
) -> SimulationOutput {
    let integrator = EnsembleIntegrator(events: eventArrays(schedule), params: params)
    var y = integrator.makeInitialState(initialFood: initialFood)
    var bac = [Double](repeating: 0, count: integrator.sampleCount)

    integrator.fillBac(y, into: &bac)
    var tValues = [0.0]
    var bacByTime = [bac]
    var time = 0.0
    while time < tEnd - 1e-9 {
        let step = min(dt, tEnd - time)
        integrator.step(time, &y, step)
        time += step
        integrator.fillBac(y, into: &bac)
        tValues.append(time)
        bacByTime.append(bac)
    }
    return SimulationOutput(t: tValues, bacByTime: bacByTime)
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
    let integrator = EnsembleIntegrator(events: eventArrays(schedule), params: params)
    var y = integrator.makeInitialState(initialFood: initialFood)
    var bac = [Double](repeating: 0, count: integrator.sampleCount)

    var time = 0.0
    integrator.fillBac(y, into: &bac)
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
        integrator.step(time, &y, step)
        time += step

        integrator.fillBac(y, into: &bac)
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
        safetyOkPeak: pPeak <= safetyCeiling,
        terminalGoalMet: terminalTarget.map { pFinal <= $0 },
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
