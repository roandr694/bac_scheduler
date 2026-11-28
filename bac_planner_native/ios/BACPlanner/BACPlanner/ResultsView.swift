import SwiftUI

struct ResultsView: View {
    let result: OptimizationResult
    let phases: [Phase]
    let riskLines: [RiskLine]
    let safetyCeiling: Double
    let isStale: Bool

    private var matchRating: (label: String, color: Color) {
        switch result.diagnostics.trackingErr {
        case ..<0.7: return ("Excellent", .green)
        case ..<1.5: return ("Good", .mint)
        case ..<3.0: return ("Fair", .orange)
        default: return ("Loose", .red)
        }
    }

    private var planSummary: String {
        let drinks = result.diagnostics.nDrinks
        let std = result.diagnostics.totalStdDrinks
        let peak = formatBac(result.diagnostics.pPeak)
        let final = formatBac(result.diagnostics.pFinal)
        if drinks == 0 {
            return "The selected schedule contains no drinks. The chart shows its distance from your target."
        }
        let safety = result.diagnostics.safetyOkPeak
            ? "stays under your BAC limit"
            : "would cross your BAC limit — consider lowering the curve"
        return "\(drinks) drinks (~\(String(format: "%.1f", std)) standard). "
            + "Cautious-case BAC peaks near \(peak) and ends near \(final), and \(safety)."
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Calculated Result")
                    .font(.title3.weight(.semibold))
                if isStale {
                    Text("Out of date")
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(Color.yellow.opacity(0.22), in: Capsule())
                }
                Spacer()
                Text("Curve match: \(matchRating.label)")
                    .font(.caption.weight(.semibold))
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(matchRating.color.opacity(0.18), in: Capsule())
                    .foregroundStyle(matchRating.color)
            }

            Text(planSummary)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
                .background(Color.appSecondaryBackground, in: RoundedRectangle(cornerRadius: 8))

            ResultChartView(result: result, phases: phases, riskLines: riskLines, safetyCeiling: safetyCeiling)
                .frame(height: 280)

            HStack(spacing: 14) {
                LegendDot(color: .orange, text: "Target you drew", dashed: true)
                LegendDot(color: .cyan, text: "Likely BAC", dashed: false)
                LegendDot(color: Color.cyan.opacity(0.4), text: "Range (p10–p90)", dashed: false)
            }
            .font(.caption2)
            .foregroundStyle(.secondary)

            LazyVGrid(columns: [GridItem(.adaptive(minimum: 145), spacing: 10)], spacing: 10) {
                DiagnosticTile(title: "Drinks", value: "\(result.diagnostics.nDrinks)")
                DiagnosticTile(title: "Std Drinks", value: String(format: "%.1f", result.diagnostics.totalStdDrinks))
                DiagnosticTile(title: "Peak BAC (cautious)", value: formatBac(result.diagnostics.pPeak))
                DiagnosticTile(title: "Final BAC (cautious)", value: formatBac(result.diagnostics.pFinal))
                DiagnosticTile(title: "Curve Match", value: matchRating.label)
                DiagnosticTile(title: "Taper", value: result.diagnostics.taperLabel)
            }

            Text("“Cautious” values are the 90th-percentile (p90) of the uncertainty model — the app plans against a worse-than-typical body response, not the average.")
                .font(.caption2)
                .foregroundStyle(.secondary)

            VStack(alignment: .leading, spacing: 8) {
                Text("Drink Schedule")
                    .font(.headline)
                if result.schedule.isEmpty {
                    Text("No drinks were selected by the optimizer.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(result.schedule) { event in
                        HStack(alignment: .top) {
                            Text(formatHours(event.tStart))
                                .font(.caption.weight(.semibold))
                                .frame(width: 62, alignment: .leading)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(event.drinkName)
                                    .font(.subheadline.weight(.semibold))
                                Text("\(event.description) - \(event.servings, specifier: "%.2f") serving equivalents")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Text("\(event.stdDrinks, specifier: "%.2f") std")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 6)
                    }
                }
            }
            .padding()
            .background(Color.appSecondaryBackground, in: RoundedRectangle(cornerRadius: 10))
        }
    }
}

struct LegendDot: View {
    let color: Color
    let text: String
    let dashed: Bool

    var body: some View {
        HStack(spacing: 4) {
            Circle()
                .fill(color)
                .frame(width: 8, height: 8)
                .opacity(dashed ? 0.9 : 1)
            Text(text)
        }
    }
}

struct DiagnosticTile: View {
    let title: String
    let value: String

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title.uppercased())
                .font(.caption)
                .foregroundStyle(.secondary)
            Text(value)
                .font(.title3.weight(.semibold))
                .foregroundStyle(.primary)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding()
        .background(Color.appSecondaryBackground, in: RoundedRectangle(cornerRadius: 10))
    }
}

struct ResultChartView: View {
    let result: OptimizationResult
    let phases: [Phase]
    let riskLines: [RiskLine]
    let safetyCeiling: Double

    private var maxT: Double {
        max(
            result.terminalAnalysis.effectiveTEndHr,
            result.trajectory.t.max() ?? result.terminalAnalysis.effectiveTEndHr,
            result.target.t.max() ?? result.terminalAnalysis.effectiveTEndHr
        )
    }

    private var totalDuration: Double {
        phases.reduce(0) { $0 + $1.duration }
    }

    private var maxBAC: Double {
        let trajectoryMax = result.trajectory.bacP90.max() ?? 0
        let targetMax = result.target.bac.max() ?? 0
        let riskMax = riskLines.map(\.bac).max() ?? 0.15
        return max(0.05, max(max(trajectoryMax, targetMax), max(riskMax, safetyCeiling)) * 1.08)
    }

    private var phaseRanges: [(phase: Phase, start: Double, end: Double)] {
        var cursor = 0.0
        return phases.map { phase in
            let start = cursor
            cursor += max(phase.duration, 0)
            return (phase, start, cursor)
        }
    }

    var body: some View {
        GeometryReader { geometry in
            let plot = plotRect(in: geometry.size)

            ZStack(alignment: .topLeading) {
                Canvas { context, size in
                    drawBackground(context: &context, plot: plot)
                    drawPhases(context: &context, plot: plot)
                    drawRiskLines(context: &context, plot: plot)
                    drawBand(context: &context, plot: plot)
                    drawSeries(
                        context: &context,
                        t: result.target.t,
                        bac: result.target.bac,
                        plot: plot,
                        color: .orange,
                        lineWidth: 2,
                        dashed: true
                    )
                    drawSeries(
                        context: &context,
                        t: result.trajectory.t,
                        bac: result.trajectory.bacP50,
                        plot: plot,
                        color: .cyan,
                        lineWidth: 3,
                        dashed: false
                    )
                    drawAxes(context: &context, plot: plot)
                }

                ForEach(phaseRanges, id: \.start) { range in
                    Text(range.phase.name)
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .frame(width: max(40, x(range.end, plot: plot) - x(range.start, plot: plot) - 6))
                        .position(
                            x: (x(range.start, plot: plot) + x(range.end, plot: plot)) / 2,
                            y: plot.minY + 12
                        )
                }
            }
            .background(Color.appBackground, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.appSeparator, lineWidth: 1))
        }
    }

    private func plotRect(in size: CGSize) -> CGRect {
        CGRect(
            x: 42,
            y: 18,
            width: max(1, size.width - 64),
            height: max(1, size.height - 56)
        )
    }

    private func x(_ t: Double, plot: CGRect) -> CGFloat {
        plot.minX + plot.width * CGFloat(min(max(t / max(maxT, 0.01), 0), 1))
    }

    private func y(_ bac: Double, plot: CGRect) -> CGFloat {
        plot.maxY - plot.height * CGFloat(min(max(bac / maxBAC, 0), 1))
    }

    private func drawBackground(context: inout GraphicsContext, plot: CGRect) {
        context.fill(Path(plot), with: .color(Color.appSecondaryBackground.opacity(0.35)))
    }

    private func drawPhases(context: inout GraphicsContext, plot: CGRect) {
        for range in phaseRanges {
            let rect = CGRect(
                x: x(range.start, plot: plot),
                y: plot.minY,
                width: max(1, x(range.end, plot: plot) - x(range.start, plot: plot)),
                height: plot.height
            )
            context.fill(Path(rect), with: .color(phaseColor(range.phase).opacity(0.14)))
        }

        if totalDuration < maxT {
            let rect = CGRect(
                x: x(totalDuration, plot: plot),
                y: plot.minY,
                width: max(1, plot.maxX - x(totalDuration, plot: plot)),
                height: plot.height
            )
            context.fill(Path(rect), with: .color(Color.green.opacity(0.06)))
        }
    }

    private func drawRiskLines(context: inout GraphicsContext, plot: CGRect) {
        for line in riskLines {
            let yPos = y(line.bac, plot: plot)
            var path = Path()
            path.move(to: CGPoint(x: plot.minX, y: yPos))
            path.addLine(to: CGPoint(x: plot.maxX, y: yPos))
            context.stroke(
                path,
                with: .color(riskColor(line.bac).opacity(0.7)),
                style: StrokeStyle(lineWidth: 1, dash: [5, 5])
            )
            context.draw(
                Text(formatBac(line.bac)).font(.caption2).foregroundStyle(riskColor(line.bac)),
                at: CGPoint(x: plot.maxX - 2, y: yPos - 8),
                anchor: .trailing
            )
        }
    }

    private func drawAxes(context: inout GraphicsContext, plot: CGRect) {
        var axes = Path()
        axes.move(to: CGPoint(x: plot.minX, y: plot.minY))
        axes.addLine(to: CGPoint(x: plot.minX, y: plot.maxY))
        axes.addLine(to: CGPoint(x: plot.maxX, y: plot.maxY))
        context.stroke(axes, with: .color(Color.appSeparator), lineWidth: 1)

        let tickCount = max(1, Int(ceil(maxT)))
        for tick in 0...tickCount {
            let xPos = x(Double(tick), plot: plot)
            context.draw(
                Text("\(tick)h").font(.caption2).foregroundStyle(.secondary),
                at: CGPoint(x: xPos, y: plot.maxY + 14),
                anchor: .center
            )
        }
    }

    private func drawBand(context: inout GraphicsContext, plot: CGRect) {
        let tValues = result.trajectory.t
        guard !tValues.isEmpty,
              result.trajectory.bacP10.count == tValues.count,
              result.trajectory.bacP90.count == tValues.count else {
            return
        }

        var band = Path()
        band.move(to: CGPoint(x: x(tValues[0], plot: plot), y: y(result.trajectory.bacP90[0], plot: plot)))
        for index in tValues.indices {
            band.addLine(to: CGPoint(x: x(tValues[index], plot: plot), y: y(result.trajectory.bacP90[index], plot: plot)))
        }
        for index in tValues.indices.reversed() {
            band.addLine(to: CGPoint(x: x(tValues[index], plot: plot), y: y(result.trajectory.bacP10[index], plot: plot)))
        }
        band.closeSubpath()
        context.fill(band, with: .color(Color.cyan.opacity(0.18)))
    }

    private func drawSeries(
        context: inout GraphicsContext,
        t: [Double],
        bac: [Double],
        plot: CGRect,
        color: Color,
        lineWidth: CGFloat,
        dashed: Bool
    ) {
        guard !t.isEmpty, t.count == bac.count else { return }
        var path = Path()
        path.move(to: CGPoint(x: x(t[0], plot: plot), y: y(bac[0], plot: plot)))
        for index in t.indices.dropFirst() {
            path.addLine(to: CGPoint(x: x(t[index], plot: plot), y: y(bac[index], plot: plot)))
        }
        context.stroke(
            path,
            with: .color(color),
            style: StrokeStyle(lineWidth: lineWidth, lineCap: .round, lineJoin: .round, dash: dashed ? [7, 5] : [])
        )
    }

    private func phaseColor(_ phase: Phase) -> Color {
        switch phase.mode {
        case .sipOverPhase:
            return .blue
        case .individualServings:
            return .orange
        case .noDrinks:
            return .gray
        }
    }

    private func riskColor(_ bac: Double) -> Color {
        if bac >= 0.15 { return .red }
        if bac >= 0.08 { return .orange }
        if bac >= 0.05 { return .green }
        return .mint
    }
}
