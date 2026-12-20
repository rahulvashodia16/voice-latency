// Input is one ASR hypothesis per line. The only output is up to four part-of-speech tags.
// The tagger is built into macOS. It has no access to the comparison data.
import Foundation
import NaturalLanguage

let tagger = NLTagger(tagSchemes: [.lexicalClass])
while let text = readLine() {
    var tags: [String] = []
    if !text.isEmpty {
        tagger.string = text
        let range = text.startIndex..<text.endIndex
        tagger.setLanguage(.english, range: range)
        tagger.enumerateTags(
            in: range, unit: .word, scheme: .lexicalClass,
            options: [.omitWhitespace, .omitPunctuation]
        ) { tag, _ in
            tags.append(tag?.rawValue ?? "Unknown")
            return tags.count < 4
        }
        tagger.string = nil
    }
    print(tags.joined(separator: " "))
    fflush(stdout)
}
