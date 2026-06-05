import SwiftUI

struct SetupView: View {
    var body: some View {
        NavigationStack {
            Form {
                PlanNameSection()
                AboutYouSection()
                TimelineSection()
                DrinksSection()
                BoundariesSection()
            }
            .navigationTitle("Setup")
        }
    }
}

struct PlanNameSection: View {
    @EnvironmentObject private var store: PlannerStore

    var body: some View {
        Section {
            TextField("Plan name", text: $store.planTitle)
            Picker("Calculation quality", selection: $store.quality) {
                ForEach(CalculationQuality.allCases) { quality in
                    Text(quality.label).tag(quality)
                }
            }
            .onChange(of: store.quality) { _, _ in store.markSetupChanged() }

            Text("Higher quality uses more uncertainty samples and optimizer passes. Quick is useful while experimenting.")
                .font(.footnote)
                .foregroundStyle(.secondary)

            HStack {
                Button("Save Plan") {
                    store.saveCurrentPlan()
                }
                Button("Save as New") {
                    store.saveAsNewPlan()
                }
            }
        } header: {
            Text("Plan")
        } footer: {
            Text("Saved plans are editable. Calculated results are saved separately in Library.")
        }
    }
}

struct AboutYouSection: View {
    @EnvironmentObject private var store: PlannerStore

    var body: some View {
        Section {
            Picker("Sex", selection: $store.profile.sex) {
                ForEach(Sex.allCases) { sex in
                    Text(sex.label).tag(sex)
                }
            }
            .onChange(of: store.profile.sex) { _, _ in store.markSetupChanged() }

            Stepper(value: $store.profile.weightKg, in: 35...220, step: 0.5) {
                Text("Weight: \(store.profile.weightKg, specifier: "%.1f") kg")
            }
            .onChange(of: store.profile.weightKg) { _, _ in store.markSetupChanged() }

            Stepper(value: $store.profile.heightCm, in: 120...230, step: 1) {
                Text("Height: \(store.profile.heightCm, specifier: "%.0f") cm")
            }
            .onChange(of: store.profile.heightCm) { _, _ in store.markSetupChanged() }

            Stepper(value: $store.profile.ageYears, in: 18...100, step: 1) {
                Text("Age: \(store.profile.ageYears, specifier: "%.0f")")
            }
            .onChange(of: store.profile.ageYears) { _, _ in store.markSetupChanged() }

            Picker("Tolerance", selection: $store.profile.tolerance) {
                ForEach(ToleranceLevel.allCases) { tolerance in
                    Text(tolerance.label).tag(tolerance)
                }
            }
            .onChange(of: store.profile.tolerance) { _, _ in store.markSetupChanged() }

            Picker("Meal size", selection: $store.profile.mealSize) {
                ForEach(MealSize.allCases) { meal in
                    Text(meal.label).tag(meal)
                }
            }
            .onChange(of: store.profile.mealSize) { _, _ in store.markSetupChanged() }

            Picker("Meal type", selection: $store.profile.mealComposition) {
                ForEach(MealComposition.allCases) { composition in
                    Text(composition.label).tag(composition)
                }
            }
            .onChange(of: store.profile.mealComposition) { _, _ in store.markSetupChanged() }

            Stepper(value: $store.profile.hoursSinceMeal, in: 0...12, step: 0.25) {
                Text("Hours since meal: \(store.profile.hoursSinceMeal, specifier: "%.2f")")
            }
            .onChange(of: store.profile.hoursSinceMeal) { _, _ in store.markSetupChanged() }
        } header: {
            Text("About You")
        } footer: {
            Text("These inputs shape the model’s body water, absorption, and elimination estimates.")
        }
    }
}

struct TimelineSection: View {
    @EnvironmentObject private var store: PlannerStore

    var body: some View {
        Section {
            if store.phases.isEmpty {
                Text("Add at least one phase to describe the night.")
                    .foregroundStyle(.secondary)
            }

            ForEach(store.phases.indices, id: \.self) { index in
                NavigationLink {
                    PhaseEditor(phaseIndex: index)
                } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(store.phases[index].name)
                        Text("\(store.phases[index].mode.label) - \(store.phases[index].duration, specifier: "%.2f")h")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            .onDelete { offsets in
                store.phases.remove(atOffsets: offsets)
                store.markSetupChanged()
            }
            .onMove { source, destination in
                store.phases.move(fromOffsets: source, toOffset: destination)
                store.markSetupChanged()
            }

            Button {
                store.phases.append(Phase(
                    id: UUID(),
                    name: "Phase \(store.phases.count + 1)",
                    duration: 1,
                    mode: .sipOverPhase,
                    style: .relaxed,
                    menu: Defaults.builtInDrinks.map(\.key)
                ))
                store.markSetupChanged()
            } label: {
                Label("Add phase", systemImage: "plus")
            }
        } header: {
            Text("Night Timeline")
        } footer: {
            Text("Phases define when drinks are possible and which options are available.")
        }
    }
}

struct PhaseEditor: View {
    @EnvironmentObject private var store: PlannerStore
    let phaseIndex: Int

    var body: some View {
        Form {
            if store.phases.indices.contains(phaseIndex) {
                Section {
                    TextField("Name", text: binding(\.name))
                        .onChange(of: store.phases[phaseIndex].name) { _, _ in store.markSetupChanged() }

                    Stepper(value: binding(\.duration), in: 0.25...12, step: 0.25) {
                        Text("Duration: \(store.phases[phaseIndex].duration, specifier: "%.2f")h")
                    }
                    .onChange(of: store.phases[phaseIndex].duration) { _, _ in store.markSetupChanged() }

                    Picker("Mode", selection: binding(\.mode)) {
                        ForEach(PhaseMode.allCases) { mode in
                            Text(mode.label).tag(mode)
                        }
                    }
                    .onChange(of: store.phases[phaseIndex].mode) { _, _ in store.markSetupChanged() }

                    Text(store.phases[phaseIndex].mode.helperText)
                        .font(.footnote)
                        .foregroundStyle(.secondary)

                    Picker("Serving pace", selection: binding(\.style)) {
                        ForEach(PhaseStyle.allCases) { style in
                            Text(style.label).tag(style)
                        }
                    }
                    .disabled(store.phases[phaseIndex].mode == .noDrinks)
                    .onChange(of: store.phases[phaseIndex].style) { _, _ in store.markSetupChanged() }
                } header: {
                    Text("Phase")
                }

                if store.phases[phaseIndex].mode != .noDrinks {
                    Section {
                        ForEach(store.allDrinks) { drink in
                            Toggle(drink.name, isOn: Binding(
                                get: { store.phases[phaseIndex].menu.contains(drink.key) },
                                set: { isOn in
                                    if isOn {
                                        if !store.phases[phaseIndex].menu.contains(drink.key) {
                                            store.phases[phaseIndex].menu.append(drink.key)
                                        }
                                    } else {
                                        store.phases[phaseIndex].menu.removeAll { $0 == drink.key }
                                    }
                                    store.markSetupChanged()
                                }
                            ))
                        }
                    } header: {
                        Text("Drink Options")
                    } footer: {
                        Text("The optimizer only chooses from selected drinks during this phase.")
                    }
                }
            }
        }
        .navigationTitle("Edit Phase")
    }

    private func binding<Value>(_ keyPath: WritableKeyPath<Phase, Value>) -> Binding<Value> {
        Binding(
            get: { store.phases[phaseIndex][keyPath: keyPath] },
            set: { store.phases[phaseIndex][keyPath: keyPath] = $0 }
        )
    }
}

struct DrinksSection: View {
    @EnvironmentObject private var store: PlannerStore
    @State private var name = "Custom drink"
    @State private var abv = 0.12
    @State private var volume = 150.0
    @State private var sipMinutes = 30.0
    @State private var ka = 2.5
    @State private var carbonation = 1.0

    var body: some View {
        Section {
            ForEach(store.allDrinks) { drink in
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(drink.name)
                        Text("\(drink.abv * 100, specifier: "%.1f")% ABV, \(drink.volumeMl, specifier: "%.0f") ml, \(drink.standardDrinks, specifier: "%.2f") std")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    if !drink.isBuiltIn {
                        Button(role: .destructive) {
                            store.deleteCustomDrink(drink)
                        } label: {
                            Image(systemName: "trash")
                        }
                        .buttonStyle(.borderless)
                    }
                }
            }

            DisclosureGroup("Add Custom Drink") {
                TextField("Name", text: $name)
                Stepper(value: $abv, in: 0.01...0.95, step: 0.01) {
                    Text("ABV: \(abv * 100, specifier: "%.1f")%")
                }
                Stepper(value: $volume, in: 10...1000, step: 5) {
                    Text("Volume: \(volume, specifier: "%.0f") ml")
                }
                Stepper(value: $sipMinutes, in: 1...180, step: 1) {
                    Text("Typical sip time: \(sipMinutes, specifier: "%.0f") min")
                }
                Stepper(value: $ka, in: 0.1...8, step: 0.1) {
                    Text("Absorption rate: \(ka, specifier: "%.1f") h^-1")
                }
                Stepper(value: $carbonation, in: 0.5...2.5, step: 0.05) {
                    Text("Carbonation: \(carbonation, specifier: "%.2f")")
                }
                Button("Save Drink") {
                    store.addCustomDrink(
                        name: name,
                        abv: abv,
                        volumeMl: volume,
                        sipMinutes: sipMinutes,
                        ka: ka,
                        carbonation: carbonation
                    )
                }
            }
        } header: {
            Text("Drinks")
        } footer: {
            Text("Drink options define serving size, strength, and absorption timing.")
        }
    }
}

struct BoundariesSection: View {
    @EnvironmentObject private var store: PlannerStore

    var body: some View {
        Section {
            Stepper(value: $store.constraints.bacUpperLimit, in: 0.01...0.30, step: 0.005) {
                Text("BAC upper limit: \(formatBac(store.constraints.bacUpperLimit))")
            }
            .onChange(of: store.constraints.bacUpperLimit) { _, _ in store.markSetupChanged() }

            Text("The optimizer treats this as a hard upper boundary for the p90 curve.")
                .font(.footnote)
                .foregroundStyle(.secondary)

            Picker("After-night taper", selection: $store.taperGoal) {
                ForEach(TaperGoal.allCases) { goal in
                    Text(goal.label).tag(goal)
                }
            }
            .onChange(of: store.taperGoal) { _, _ in store.markSetupChanged() }

            Text(store.taperGoal.helperText)
                .font(.footnote)
                .foregroundStyle(.secondary)

            Stepper(value: $store.constraints.afterNightPreviewHr, in: 0.5...8, step: 0.25) {
                Text("After-night preview: \(store.constraints.afterNightPreviewHr, specifier: "%.2f")h")
            }
            .onChange(of: store.constraints.afterNightPreviewHr) { _, _ in store.markSetupChanged() }

            Stepper(value: $store.constraints.maxTaperWindowHr, in: 1...16, step: 0.25) {
                Text("Max taper window: \(store.constraints.maxTaperWindowHr, specifier: "%.2f")h")
            }
            .onChange(of: store.constraints.maxTaperWindowHr) { _, _ in store.markSetupChanged() }
        } header: {
            Text("Boundaries")
        } footer: {
            Text("These settings guide planning and visualization. They do not imply fitness to drive or medical safety.")
        }
    }
}
