import SwiftUI

#if canImport(UIKit)
import UIKit
private func curveImpactHaptic() { UIImpactFeedbackGenerator(style: .light).impactOccurred() }
private func curveSelectionHaptic() { UISelectionFeedbackGenerator().selectionChanged() }
#else
private func curveImpactHaptic() {}
private func curveSelectionHaptic() {}
#endif

struct CurveEditorView: View {
    @Binding var anchors: [Anchor]
    let phases: [Phase]
    let riskLines: [RiskLine]
    let suggestedAnchors: [Anchor]?
    let totalDuration: Double
    let tEnd: Double
    let safetyCeiling: Double
    var onChanged: () -> Void

    /// Index currently being dragged, so we can highlight it.
    @State private var activeIndex: Int?

    private let minTimeGapHr = 0.05      // keep anchors from stacking in time
    private let anchorHitRadius: CGFloat = 26

    private var maxBAC: Double {
        let anchorMax = anchors.map(\.bac).max() ?? 0
        let suggestedMax = suggestedAnchors?.map(\.bac).max() ?? 0
        let riskMax = riskLines.map(\.bac).max() ?? 0.15
        return max(0.05, max(max(anchorMax, suggestedMax), max(riskMax, safetyCeiling)) * 1.08)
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
        VStack(alignment: .leading, spacing: 6) {
            GeometryReader { geometry in
                let plot = plotRect(in: geometry.size)

                ZStack(alignment: .topLeading) {
                    Canvas { context, _ in
                        drawBackground(context: &context, plot: plot)
                        drawPhases(context: &context, plot: plot)
                        drawRiskLines(context: &context, plot: plot)
                        drawAxes(context: &context, plot: plot)
                        if let suggestedAnchors {
                            drawLine(
                                context: &context,
                                anchors: suggestedAnchors,
                                plot: plot,
                                color: Color.green.opacity(0.75),
                                lineWidth: 2,
                                dashed: true
                            )
                        }
                        drawLine(
                            context: &context,
                            anchors: anchors,
                            plot: plot,
                            color: .orange,
                            lineWidth: 3,
                            dashed: false
                        )
                    }
                    .contentShape(Rectangle())
                    .gesture(addAnchorGesture(plot: plot))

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

                    ForEach(anchors.indices, id: \.self) { index in
                        anchorHandle(index: index, plot: plot)
                    }
                }
                .coordinateSpace(name: "curve-editor")
                .background(Color.appBackground, in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.appSeparator, lineWidth: 1))
            }

            Text("Drag a point to reshape. Tap empty space to add one, long-press a middle point to remove it.")
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
    }

    // MARK: - Anchor handle

    @ViewBuilder
    private func anchorHandle(index: Int, plot: CGRect) -> some View {
        let anchor = anchors[index]
        let isEndpoint = index == 0 || index == anchors.count - 1
        let isActive = activeIndex == index
        VStack(spacing: 3) {
            Text(formatBac(anchor.bac))
                .font(.caption2.weight(.semibold))
                .foregroundStyle(.orange)
                .padding(.horizontal, 5)
                .padding(.vertical, 2)
                .background(.thinMaterial, in: Capsule())
            Circle()
                .fill(Color.appBackground)
                .overlay(Circle().stroke(Color.orange, lineWidth: isActive ? 4 : 3))
                .frame(width: isActive ? 26 : 22, height: isActive ? 26 : 22)
        }
        .position(x: x(anchor.t, plot: plot), y: y(anchor.bac, plot: plot) - 16)
        .gesture(
            DragGesture(coordinateSpace: .named("curve-editor"))
                .onChanged { value in
                    guard anchors.indices.contains(index) else { return }
                    if activeIndex != index {
                        activeIndex = index
                        curveSelectionHaptic()
                    }
                    anchors[index].bac = clampedBAC(fromY: value.location.y, plot: plot)
                    if !isEndpoint {
                        anchors[index].t = clampedTime(fromX: value.location.x, index: index, plot: plot)
                    }
                }
                .onEnded { _ in
                    activeIndex = nil
                    anchors.sort { $0.t < $1.t }
                    onChanged()
                }
        )
        .simultaneousGesture(
            LongPressGesture(minimumDuration: 0.45).onEnded { _ in
                removeAnchor(at: index)
            }
        )
        .accessibilityLabel(anchor.label ?? "Curve point at \(formatHours(anchor.t))")
        .accessibilityValue(formatBac(anchor.bac))
    }

    // MARK: - Editing gestures

    private func addAnchorGesture(plot: CGRect) -> some Gesture {
        SpatialTapGesture(coordinateSpace: .named("curve-editor"))
            .onEnded { value in
                addAnchor(at: value.location, plot: plot)
            }
    }

    private func addAnchor(at location: CGPoint, plot: CGRect) {
        let newT = time(fromX: location.x, plot: plot)
        let newBac = clampedBAC(fromY: location.y, plot: plot)
        // Ignore taps that land on an existing point (those are drags).
        for anchor in anchors {
            let dx = x(anchor.t, plot: plot) - location.x
            let dy = (y(anchor.bac, plot: plot) - 16) - location.y
            if (dx * dx + dy * dy).squareRoot() < anchorHitRadius { return }
        }
        var updated = anchors
        updated.append(Anchor(t: newT, bac: newBac, label: nil, weight: nil))
        updated.sort { $0.t < $1.t }
        anchors = updated
        curveImpactHaptic()
        onChanged()
    }

    private func removeAnchor(at index: Int) {
        guard anchors.indices.contains(index) else { return }
        // Keep the endpoints (start and after-night end) so the curve always
        // spans the full night, and never drop below a usable handful of points.
        guard index != 0, index != anchors.count - 1, anchors.count > 3 else { return }
        anchors.remove(at: index)
        activeIndex = nil
        curveImpactHaptic()
        onChanged()
    }

    private func clampedTime(fromX rawX: CGFloat, index: Int, plot: CGRect) -> Double {
        let proposed = time(fromX: rawX, plot: plot)
        let lower = index > 0 ? anchors[index - 1].t + minTimeGapHr : 0
        let upper = index < anchors.count - 1 ? anchors[index + 1].t - minTimeGapHr : tEnd
        return min(max(proposed, lower), max(lower, upper))
    }

    // MARK: - Geometry

    private func plotRect(in size: CGSize) -> CGRect {
        CGRect(
            x: 42,
            y: 18,
            width: max(1, size.width - 64),
            height: max(1, size.height - 56)
        )
    }

    private func x(_ t: Double, plot: CGRect) -> CGFloat {
        plot.minX + plot.width * CGFloat(min(max(t / max(tEnd, 0.01), 0), 1))
    }

    private func y(_ bac: Double, plot: CGRect) -> CGFloat {
        plot.maxY - plot.height * CGFloat(min(max(bac / maxBAC, 0), 1))
    }

    private func time(fromX rawX: CGFloat, plot: CGRect) -> Double {
        let fraction = Double((rawX - plot.minX) / plot.width)
        return min(max(0, fraction * tEnd), tEnd)
    }

    private func clampedBAC(fromY rawY: CGFloat, plot: CGRect) -> Double {
        let fraction = Double((plot.maxY - rawY) / plot.height)
        return min(max(0, fraction * maxBAC), safetyCeiling)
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
            context.fill(Path(rect), with: .color(phaseColor(range.phase).opacity(0.16)))
        }

        if totalDuration < tEnd {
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
            let label = Text("\(formatBac(line.bac)) \(line.label)")
                .font(.caption2)
                .foregroundStyle(riskColor(line.bac))
            context.draw(label, at: CGPoint(x: plot.maxX - 2, y: yPos - 8), anchor: .trailing)
        }
    }

    private func drawAxes(context: inout GraphicsContext, plot: CGRect) {
        var axes = Path()
        axes.move(to: CGPoint(x: plot.minX, y: plot.minY))
        axes.addLine(to: CGPoint(x: plot.minX, y: plot.maxY))
        axes.addLine(to: CGPoint(x: plot.maxX, y: plot.maxY))
        context.stroke(axes, with: .color(Color.appSeparator), lineWidth: 1)

        let tickCount = max(1, Int(ceil(tEnd)))
        for tick in 0...tickCount {
            let t = Double(tick)
            let xPos = x(t, plot: plot)
            var tickPath = Path()
            tickPath.move(to: CGPoint(x: xPos, y: plot.maxY))
            tickPath.addLine(to: CGPoint(x: xPos, y: plot.maxY + 4))
            context.stroke(tickPath, with: .color(.secondary.opacity(0.5)), lineWidth: 1)
            context.draw(
                Text("\(tick)h").font(.caption2).foregroundStyle(.secondary),
                at: CGPoint(x: xPos, y: plot.maxY + 14),
                anchor: .center
            )
        }

        context.draw(
            Text("BAC").font(.caption2).foregroundStyle(.secondary),
            at: CGPoint(x: 14, y: plot.midY),
            anchor: .center
        )
    }

    private func drawLine(
        context: inout GraphicsContext,
        anchors lineAnchors: [Anchor],
        plot: CGRect,
        color: Color,
        lineWidth: CGFloat,
        dashed: Bool
    ) {
        let sorted = lineAnchors.sorted { $0.t < $1.t }
        guard let first = sorted.first else { return }
        var path = Path()
        path.move(to: CGPoint(x: x(first.t, plot: plot), y: y(first.bac, plot: plot)))
        for anchor in sorted.dropFirst() {
            path.addLine(to: CGPoint(x: x(anchor.t, plot: plot), y: y(anchor.bac, plot: plot)))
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
        default:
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
