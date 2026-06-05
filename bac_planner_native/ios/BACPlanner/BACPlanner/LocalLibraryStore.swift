import Foundation

enum LocalLibraryStore {
    static func load() -> LibraryState {
        let url = libraryURL()
        guard let data = try? Data(contentsOf: url) else {
            return LibraryState(plans: [], results: [], customDrinks: [])
        }
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return (try? decoder.decode(LibraryState.self, from: data)) ?? LibraryState(plans: [], results: [], customDrinks: [])
    }

    static func save(_ state: LibraryState) throws {
        let url = libraryURL()
        try FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        let data = try encoder.encode(state)
        try data.write(to: url, options: [.atomic])
    }

    private static func libraryURL() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        return base
            .appendingPathComponent("NightCurve", isDirectory: true)
            .appendingPathComponent("library.json")
    }
}
