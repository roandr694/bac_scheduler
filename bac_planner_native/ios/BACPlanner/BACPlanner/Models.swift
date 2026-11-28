import Foundation

enum Sex: String, Codable, CaseIterable, Identifiable {
    case male
    case female

    var id: String { rawValue }
    var label: String { rawValue.capitalized }
}

enum ToleranceLevel: String, Codable, CaseIterable, Identifiable {
    case occasional
    case moderate
    case heavy
    case chronic

    var id: String { rawValue }
    var label: String {
        switch self {
        case .occasional: return "Occasional"
        case .moderate: return "Moderate"
        case .heavy: return "Heavy"
        case .chronic: return "Chronic"
        }
    }

    var vmaxMultiplier: Double {
        switch self {
        case .occasional: return 1.0
        case .moderate: return 1.15
        case .heavy: return 1.30
        case .chronic: return 1.45
        }
    }
}

enum MealSize: String, Codable, CaseIterable, Identifiable {
    case none
    case snack
    case small
    case medium
    case large

    var id: String { rawValue }
    var label: String {
        switch self {
        case .none: return "No meal"
        case .snack: return "Snack"
        case .small: return "Small"
        case .medium: return "Medium"
        case .large: return "Large"
        }
    }

    var foodBuffer: Double {
        switch self {
        case .none: return 0.0
        case .snack: return 0.3
        case .small: return 0.6
        case .medium: return 1.0
        case .large: return 1.5
        }
    }
}

enum MealComposition: String, Codable, CaseIterable, Identifiable {
    case carbHeavy
    case balanced
    case fatOrProteinHeavy

    var id: String { rawValue }
    var label: String {
        switch self {
        case .carbHeavy: return "Carb-heavy"
        case .balanced: return "Balanced"
        case .fatOrProteinHeavy: return "Fat/protein-heavy"
        }
    }

    var emptyingMultiplier: Double {
        switch self {
        case .carbHeavy: return 1.2
        case .balanced: return 1.0
        case .fatOrProteinHeavy: return 0.6
        }
    }
}

enum PhaseMode: String, Codable, CaseIterable, Identifiable {
    case sipOverPhase
    case noDrinks
    case individualServings

    var id: String { rawValue }
    var label: String {
        switch self {
        case .sipOverPhase: return "Sip over phase"
        case .noDrinks: return "No drinks"
        case .individualServings: return "Individual servings"
        }
    }

    var helperText: String {
        switch self {
        case .sipOverPhase:
            return "The planner may spread partial servings across this phase."
        case .noDrinks:
            return "The planner will not schedule drinks during this phase."
        case .individualServings:
            return "The planner chooses whole servings from the selected menu."
        }
    }
}

enum PhaseStyle: String, Codable, CaseIterable, Identifiable {
    case relaxed
    case fast

    var id: String { rawValue }
    var label: String {
        switch self {
        case .relaxed: return "Relaxed"
        case .fast: return "Faster rounds"
        }
    }
}

enum TaperGoal: String, Codable, CaseIterable, Identifiable {
    case curveOnly
    case lowerAfterNight
    case veryLowLater

    var id: String { rawValue }

    var label: String {
        switch self {
        case .curveOnly: return "Curve only"
        case .lowerAfterNight: return "Lower after night"
        case .veryLowLater: return "Very low later"
        }
    }

    var target: Double? {
        switch self {
        case .curveOnly: return nil
        case .lowerAfterNight: return 0.05
        case .veryLowLater: return 0.02
        }
    }

    var helperText: String {
        switch self {
        case .curveOnly:
            return "Match the curve you drew without requiring a specific final BAC."
        case .lowerAfterNight:
            return "Suggest a taper toward 0.05% after the active night."
        case .veryLowLater:
            return "Suggest a longer taper toward 0.02% after the active night."
        }
    }
}

enum CalculationQuality: String, Codable, CaseIterable, Identifiable {
    case quick
    case standard
    case high

    var id: String { rawValue }

    var label: String {
        switch self {
        case .quick: return "Quick"
        case .standard: return "Standard"
        case .high: return "High"
        }
    }

    var settings: OptimizerSettings {
        switch self {
        case .quick:
            return OptimizerSettings(samples: 48, iterations: 18, population: 20, slotMinutes: 15)
        case .standard:
            return OptimizerSettings(samples: 72, iterations: 28, population: 24, slotMinutes: 15)
        case .high:
            return OptimizerSettings(samples: 96, iterations: 30, population: 28, slotMinutes: 15)
        }
    }
}

struct OptimizerSettings: Codable, Equatable {
    var samples: Int
    var iterations: Int
    var population: Int
    var slotMinutes: Double
}

struct UserProfile: Codable, Equatable {
    var sex: Sex
    var weightKg: Double
    var heightCm: Double
    var ageYears: Double
    var tolerance: ToleranceLevel
    var mealSize: MealSize
    var mealComposition: MealComposition
    var hoursSinceMeal: Double
}

struct SubjectBiology: Codable, Equatable {
    var weightKg: Double
    var widmarkR: Double
    var vmaxGPerHr: Double
    var kmGPerL: Double = 0.12
    var foodSlowingGain: Double = 1.8
    var foodEmptyingRate: Double = 0.8
    var firstPassFraction: Double = 0.10

    var vdL: Double { weightKg * widmarkR }
}

struct DrinkType: Codable, Identifiable, Equatable {
    var id: String { key }
    var key: String
    var name: String
    var abv: Double
    var volumeMl: Double
    var kaBaseHr: Double
    var carbonationFactor: Double
    var naturalSipMin: Double
    var isBuiltIn: Bool

    var gramsAlcohol: Double { volumeMl * abv * 0.789 }
    var kaHr: Double { kaBaseHr * carbonationFactor }
    var standardDrinks: Double { gramsAlcohol / 14.0 }
}

struct Phase: Codable, Identifiable, Equatable {
    var id: UUID
    var name: String
    var duration: Double
    var mode: PhaseMode
    var style: PhaseStyle
    var menu: [String]
}

struct PlannerConstraints: Codable, Equatable {
    var bacUpperLimit: Double
    var afterNightPreviewHr: Double
    var maxTaperWindowHr: Double
}

struct Anchor: Codable, Identifiable, Equatable {
    var t: Double
    var bac: Double
    var label: String?
    var weight: Double?

    var id: Double { t }
}

struct RiskLine: Codable, Equatable {
    var bac: Double
    var label: String
}

struct TargetCurve: Codable, Equatable {
    var t: [Double]
    var bac: [Double]
    var weight: [Double]
}

struct Trajectory: Codable, Equatable {
    var t: [Double]
    var bacP10: [Double]
    var bacP50: [Double]
    var bacP90: [Double]
}

struct ScheduleEvent: Codable, Identifiable, Equatable {
    var id: UUID
    var tStart: Double
    var durationHr: Double
    var drinkKey: String
    var drinkName: String
    var grams: Double
    var stdDrinks: Double
    var servings: Double
    var description: String
}

struct FeasibilitySummary: Codable, Equatable {
    var maxDrawnBac: Double
    var currentBacAtActiveEnd: Double
    var currentBacAtEffectiveEnd: Double
    var maxPlateau: Double?
    var maxPeak: Double?
    var drinksBudget: Double?
}

struct TerminalAnalysis: Codable, Equatable {
    var terminalGoal: TaperGoal
    var terminalTarget: Double?
    var terminalWindowHr: Double
    var effectiveTEndHr: Double
    var activeEndHr: Double
    var estimatedDecayHr: Double?
    var terminalEnforcedIfOptimized: Bool
    var feasibility: FeasibilitySummary
    var warnings: [String]
    var suggestedAnchors: [Anchor]?
}

struct Diagnostics: Codable, Equatable {
    var nDrinks: Int
    var totalStdDrinks: Double
    var pPeak: Double
    var pFinal: Double
    var trackingErr: Double
    var fitness: Double
    var terminalViolation: Double
    var safetyOkPeak: Bool
    var terminalGoalMet: Bool?
    var terminalTarget: Double?
    var terminalEnforced: Bool
    var taperLabel: String
}

struct OptimizationResult: Codable, Identifiable, Equatable {
    var id: UUID
    var title: String
    var createdAt: Date
    var inputFingerprint: String
    var snapshot: PlannerSnapshot
    var trajectory: Trajectory
    var target: TargetCurve
    var schedule: [ScheduleEvent]
    var diagnostics: Diagnostics
    var terminalAnalysis: TerminalAnalysis
    var wasClamped: Bool
}

struct PlannerSnapshot: Codable, Equatable {
    var profile: UserProfile
    var phases: [Phase]
    var customDrinks: [DrinkType]
    var constraints: PlannerConstraints
    var taperGoal: TaperGoal
    var anchors: [Anchor]
    var quality: CalculationQuality

    var totalDurationHr: Double {
        phases.reduce(0) { $0 + $1.duration }
    }

    func allDrinks() -> [DrinkType] {
        Defaults.builtInDrinks + customDrinks
    }

    func drinkCatalog() -> [String: DrinkType] {
        Dictionary(uniqueKeysWithValues: allDrinks().map { ($0.key, $0) })
    }

    func fingerprint() -> String {
        var normalized = self
        let usedDrinkKeys = Set(phases.flatMap(\.menu))
        normalized.customDrinks = customDrinks
            .filter { usedDrinkKeys.contains($0.key) }
            .sorted { $0.key < $1.key }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        encoder.dateEncodingStrategy = .iso8601
        let data = (try? encoder.encode(normalized)) ?? Data()
        return data.fnv1a64Hex
    }
}

struct SavedPlan: Codable, Identifiable, Equatable {
    var id: UUID
    var title: String
    var updatedAt: Date
    var snapshot: PlannerSnapshot
}

struct LibraryState: Codable, Equatable {
    var plans: [SavedPlan]
    var results: [OptimizationResult]
    var customDrinks: [DrinkType]

    init(plans: [SavedPlan], results: [OptimizationResult], customDrinks: [DrinkType] = []) {
        self.plans = plans
        self.results = results
        self.customDrinks = customDrinks
    }

    enum CodingKeys: String, CodingKey {
        case plans
        case results
        case customDrinks
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        plans = try container.decodeIfPresent([SavedPlan].self, forKey: .plans) ?? []
        results = try container.decodeIfPresent([OptimizationResult].self, forKey: .results) ?? []
        customDrinks = try container.decodeIfPresent([DrinkType].self, forKey: .customDrinks) ?? []
    }
}

enum PlannerIssue: Identifiable, Equatable {
    case noPhases
    case invalidProfile(String)
    case emptyDrinkMenu(String)
    case curveAboveLimit

    var id: String {
        switch self {
        case .noPhases: return "noPhases"
        case .invalidProfile(let message): return "invalidProfile-\(message)"
        case .emptyDrinkMenu(let phase): return "emptyDrinkMenu-\(phase)"
        case .curveAboveLimit: return "curveAboveLimit"
        }
    }

    var message: String {
        switch self {
        case .noPhases:
            return "Add at least one timeline phase."
        case .invalidProfile(let message):
            return message
        case .emptyDrinkMenu(let phase):
            return "\(phase) allows drinks, but no drink options are selected."
        case .curveAboveLimit:
            return "The drawn curve is above your BAC upper limit. The calculation will clamp it."
        }
    }
}

enum Defaults {
    static let profile = UserProfile(
        sex: .male,
        weightKg: 75,
        heightCm: 178,
        ageYears: 30,
        tolerance: .moderate,
        mealSize: .medium,
        mealComposition: .balanced,
        hoursSinceMeal: 2
    )

    static let constraints = PlannerConstraints(
        bacUpperLimit: 0.15,
        afterNightPreviewHr: 2,
        maxTaperWindowHr: 8
    )

    static let builtInDrinks: [DrinkType] = [
        DrinkType(key: "beer", name: "Beer", abv: 0.05, volumeMl: 355, kaBaseHr: 2.0, carbonationFactor: 1.3, naturalSipMin: 45, isBuiltIn: true),
        DrinkType(key: "wine", name: "Wine", abv: 0.12, volumeMl: 148, kaBaseHr: 2.5, carbonationFactor: 1.0, naturalSipMin: 40, isBuiltIn: true),
        DrinkType(key: "champagne", name: "Champagne", abv: 0.12, volumeMl: 148, kaBaseHr: 2.5, carbonationFactor: 1.35, naturalSipMin: 30, isBuiltIn: true),
        DrinkType(key: "spirit_neat", name: "Spirit (neat)", abv: 0.40, volumeMl: 44, kaBaseHr: 3.0, carbonationFactor: 1.0, naturalSipMin: 30, isBuiltIn: true),
        DrinkType(key: "spirit_mixed", name: "Spirit (mixed)", abv: 0.14, volumeMl: 180, kaBaseHr: 2.5, carbonationFactor: 1.2, naturalSipMin: 45, isBuiltIn: true),
        DrinkType(key: "shot", name: "Shot", abv: 0.40, volumeMl: 44, kaBaseHr: 3.5, carbonationFactor: 1.0, naturalSipMin: 0.5, isBuiltIn: true)
    ]

    static let phases: [Phase] = [
        Phase(id: UUID(), name: "Pregame", duration: 1.5, mode: .sipOverPhase, style: .relaxed, menu: ["beer", "wine", "champagne", "spirit_mixed"]),
        Phase(id: UUID(), name: "Ride", duration: 0.5, mode: .noDrinks, style: .relaxed, menu: []),
        Phase(id: UUID(), name: "Night out", duration: 3.0, mode: .individualServings, style: .fast, menu: ["beer", "wine", "champagne", "spirit_mixed", "shot"])
    ]

    static let riskLines: [RiskLine] = [
        RiskLine(bac: 0.02, label: "negligible"),
        RiskLine(bac: 0.05, label: "light"),
        RiskLine(bac: 0.08, label: "US driving limit"),
        RiskLine(bac: 0.15, label: "heavy impairment")
    ]

    static func defaultSnapshot() -> PlannerSnapshot {
        let anchors = NightCurveEngine.regenerateAnchors(
            profile: profile,
            phases: phases,
            constraints: constraints
        )
        return PlannerSnapshot(
            profile: profile,
            phases: phases,
            customDrinks: [],
            constraints: constraints,
            taperGoal: .curveOnly,
            anchors: anchors,
            quality: .standard
        )
    }
}

private extension Data {
    var fnv1a64Hex: String {
        var hash: UInt64 = 0xcbf29ce484222325
        for byte in self {
            hash ^= UInt64(byte)
            hash &*= 0x100000001b3
        }
        return String(format: "%016llx", hash)
    }
}
