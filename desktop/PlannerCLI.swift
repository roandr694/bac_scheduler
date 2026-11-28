import Foundation

@main
struct PlannerCLI {
    static func main() {
        do {
            let encoder = JSONEncoder()
            encoder.dateEncodingStrategy = .iso8601
            let operation = CommandLine.arguments.dropFirst().first ?? "optimize"
            let output: Data
            if operation == "defaults" {
                output = try encoder.encode(Defaults.defaultSnapshot())
            } else {
                let input = FileHandle.standardInput.readDataToEndOfFile()
                let plan = try JSONDecoder().decode(PlannerSnapshot.self, from: input)
                switch operation {
                case "optimize":
                    output = try encoder.encode(NightCurveEngine.optimize(snapshot: plan))
                case "analyze":
                    output = try encoder.encode(NightCurveEngine.analyze(snapshot: plan))
                case "regenerate":
                    output = try encoder.encode(NightCurveEngine.regenerateAnchors(
                        profile: plan.profile, phases: plan.phases, constraints: plan.constraints))
                default:
                    throw NightCurveError.invalidPlan("Use defaults, regenerate, analyze or optimize.")
                }
            }
            FileHandle.standardOutput.write(output)
        } catch {
            FileHandle.standardError.write(Data("\(error.localizedDescription)\n".utf8))
            exit(1)
        }
    }
}
