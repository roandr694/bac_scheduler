import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var store: PlannerStore

    var body: some View {
        TabView {
            PlanView()
                .tabItem {
                    Label("Plan", systemImage: "chart.xyaxis.line")
                }

            SetupView()
                .tabItem {
                    Label("Setup", systemImage: "slider.horizontal.3")
                }

            LibraryView()
                .tabItem {
                    Label("Library", systemImage: "folder")
                }
        }
        .alert("NightCurve", isPresented: Binding(
            get: { store.errorMessage != nil },
            set: { if !$0 { store.errorMessage = nil } }
        )) {
            Button("OK", role: .cancel) { store.errorMessage = nil }
        } message: {
            Text(store.errorMessage ?? "")
        }
    }
}

struct PlanView: View {
    @EnvironmentObject private var store: PlannerStore

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    BrandHeader()

                    Text("Calculations and saved plans stay on this iPhone. NightCurve is a planning model, not medical or driving-safety advice.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color.appSecondaryBackground, in: RoundedRectangle(cornerRadius: 8))

                    if !store.issues.isEmpty {
                        IssuePanel(issues: store.issues)
                    }

                    if store.currentResultIsStale {
                        StaleResultBanner()
                    }

                    TerminalAnalysisView()

                    CurveEditorView(
                        anchors: $store.anchors,
                        phases: store.phases,
                        riskLines: Defaults.riskLines,
                        suggestedAnchors: store.analysis.suggestedAnchors,
                        totalDuration: store.totalDurationHr,
                        tEnd: store.tEndHr,
                        safetyCeiling: store.constraints.bacUpperLimit
                    ) {
                        store.markCurveChanged()
                    }
                    .frame(height: 315)

                    HStack(spacing: 12) {
                        Button {
                            store.resetCurveFromTimeline()
                        } label: {
                            Label("Reset curve", systemImage: "arrow.counterclockwise")
                        }
                        .buttonStyle(.bordered)

                        Spacer()

                        if store.isCalculating {
                            Button(role: .cancel) {
                                store.cancelBuild()
                            } label: {
                                Label("Cancel", systemImage: "xmark")
                            }
                            .buttonStyle(.bordered)
                        }

                        Button {
                            store.buildPlan()
                        } label: {
                            Label("Build Plan", systemImage: "sparkles")
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(store.isCalculating || !store.blockingIssues.isEmpty)
                    }

                    if store.isCalculating {
                        VStack(alignment: .leading, spacing: 8) {
                            ProgressView(value: store.calculationProgress)
                            Text("Building an on-device plan...")
                                .font(.footnote)
                                .foregroundStyle(.secondary)
                        }
                    }

                    if let result = store.currentResult {
                        ResultsView(
                            result: result,
                            phases: result.snapshot.phases,
                            riskLines: Defaults.riskLines,
                            safetyCeiling: result.snapshot.constraints.bacUpperLimit,
                            isStale: store.currentResultIsStale
                        )

                        HStack {
                            Button {
                                store.saveCurrentResult()
                            } label: {
                                Label("Save result", systemImage: "tray.and.arrow.down")
                            }
                            .buttonStyle(.bordered)

                            Button {
                                store.useResultAsEditablePlan(result)
                            } label: {
                                Label("Use as plan", systemImage: "arrow.uturn.backward")
                            }
                            .buttonStyle(.bordered)
                        }
                    }
                }
                .padding()
            }
            .navigationTitle("NightCurve")
        }
    }
}

struct BrandHeader: View {
    var body: some View {
        HStack(spacing: 12) {
            Image("NightCurveLogo")
                .resizable()
                .scaledToFit()
                .frame(width: 48, height: 48)
                .clipShape(RoundedRectangle(cornerRadius: 12))
            VStack(alignment: .leading, spacing: 2) {
                Text("NightCurve")
                    .font(.title2.weight(.semibold))
                Text("Shape the night. Build the plan.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            Spacer()
        }
    }
}

struct IssuePanel: View {
    let issues: [PlannerIssue]

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Needs attention")
                .font(.headline)
            ForEach(issues) { issue in
                Text(issue.message)
                    .font(.footnote)
                    .foregroundStyle(issue == .curveAboveLimit ? .orange : .red)
            }
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
    }
}

struct StaleResultBanner: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Label("Result out of date", systemImage: "exclamationmark.triangle")
                .font(.headline)
            Text("This result was calculated from earlier settings. Build Plan again to update it.")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.yellow.opacity(0.18), in: RoundedRectangle(cornerRadius: 10))
    }
}

struct TerminalAnalysisView: View {
    @EnvironmentObject private var store: PlannerStore

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(store.analysis.terminalGoal.label)
                .font(.headline)
            Text(store.analysis.terminalGoal.helperText)
                .font(.subheadline)
                .foregroundStyle(.secondary)

            if let target = store.analysis.terminalTarget {
                Text("Taper target: \(formatBac(target)) around \(formatHours(store.analysis.effectiveTEndHr)).")
                    .font(.footnote)
                Text("After-night preview: \(formatHours(store.analysis.terminalWindowHr)).")
                    .font(.footnote)
            } else {
                Text("No final BAC target is required.")
                    .font(.footnote)
            }

            ForEach(store.analysis.warnings, id: \.self) { warning in
                Text(warning)
                    .font(.footnote)
                    .foregroundStyle(.orange)
            }

            if store.analysis.suggestedAnchors != nil {
                Button {
                    store.useSuggestedCurve()
                } label: {
                    Label("Use suggested taper", systemImage: "wand.and.stars")
                }
                .buttonStyle(.bordered)
            }
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.appSecondaryBackground, in: RoundedRectangle(cornerRadius: 10))
    }
}

struct LibraryView: View {
    @EnvironmentObject private var store: PlannerStore

    var body: some View {
        NavigationStack {
            List {
                Section("Saved Plans") {
                    if store.savedPlans.isEmpty {
                        Text("No saved plans yet.")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(store.savedPlans) { plan in
                            Button {
                                store.loadPlan(plan)
                            } label: {
                                LibraryRow(title: plan.title, date: plan.updatedAt, detail: "\(plan.snapshot.phases.count) timeline phases")
                            }
                            .swipeActions {
                                Button("Delete", role: .destructive) {
                                    store.deletePlan(plan)
                                }
                            }
                        }
                    }
                }

                Section("Calculated Results") {
                    if store.savedResults.isEmpty {
                        Text("No calculated results yet.")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(store.savedResults) { result in
                            Button {
                                store.openSavedResult(result)
                            } label: {
                                LibraryRow(
                                    title: result.title,
                                    date: result.createdAt,
                                    detail: "\(result.diagnostics.nDrinks) drinks, peak \(formatBac(result.diagnostics.pPeak))"
                                )
                            }
                            .swipeActions {
                                Button("Delete", role: .destructive) {
                                    store.deleteResult(result)
                                }
                            }
                        }
                    }
                }
            }
            .navigationTitle("Library")
            .toolbar {
                ToolbarItem(placement: .automatic) {
                    Button {
                        store.saveCurrentPlan()
                    } label: {
                        Label("Save plan", systemImage: "square.and.arrow.down")
                    }
                }
            }
        }
    }
}

struct LibraryRow: View {
    let title: String
    let date: Date
    let detail: String

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title)
                .font(.headline)
                .foregroundStyle(.primary)
            Text(detail)
                .font(.footnote)
                .foregroundStyle(.secondary)
            Text(date.formatted(date: .abbreviated, time: .shortened))
                .font(.caption)
                .foregroundStyle(.tertiary)
        }
    }
}

func formatBac(_ value: Double?) -> String {
    guard let value else { return "none" }
    let roundedToHundredth = (value * 100).rounded() / 100
    if abs(value - roundedToHundredth) < 0.0005 {
        return String(format: "%.2f%%", value)
    }
    return String(format: "%.3f%%", value)
}

func formatHours(_ value: Double) -> String {
    String(format: "T+%.2fh", value)
}
