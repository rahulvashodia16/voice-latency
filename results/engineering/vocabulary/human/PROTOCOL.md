# Prespecified human speech diagnostic

The study uses one fixed list of 100 CLDR 47 territory names for every enabled observation. All 50 recordings, including quiet ones, enter the paired denominator. A 34-clip covered group is primary. The 8 other territories and 8 cardinal numbers are negative controls for unwanted changes. The assignment unit is the recording. Each pair uses the same full PCM twice. The schedule applies the assisted primary recognizer, seed 17484, lead 320 ms, tail 2400 ms and drain 300 ms. Neither reference nor prior output changes the catalog. Do not repeat failed offers or replace any row. Incomplete or disrupted trials cannot be scored as complete trials.

## Independent end marks

Listen blind to the full untrimmed 16 kHz files. Record the exclusive index immediately after the last speech sample in end_sample. For example, use 16000 for 1 second. Leave all file identifiers, checksums and sample counts intact. Note uncertainty and unusual acoustics. Prefix a safety or suitability concern with FLAG. This blocks the whole bank until resolved. Quietness by itself is not grounds to exclude. Use the original template to create a separate CSV. Seal before the first offer. A speech-end mark measures time to a final transcript in this isolated replay. It gives no measurement of answer generation, audio playback or whole-conversation latency.

## Automatic outcomes

Concatenate every final in order with a space. Case-fold NFC text and split into Unicode letter and digit runs. Scan from left to right using the longest nonoverlapping default name in the entire frozen CLDR territory list. On a place trial strict success requires exactly one full expected place and no other or repeated territory. No abbreviation, translation, synonym or spelling repair is allowed. On a number trial require no territory and one matching integer in 2–59 as decimal or English cardinal, with no other cardinal. Missing and empty finals fail. Multiple finals count in joined recognition, with a separate single-final success and split count.

Count unexpected catalog mentions and unexpected out-of-list territory mentions by multiset subtraction of reference names. Repetitions count as extras. Report numeric field loss, no finals, empty results, multiple finals, normalized sentence match and aggregate word edit distance divided by reference words. Normalize decimal 0–59 to spoken cardinals for word scoring. Other text follows the same tokenization, with no custom substitutions. List paired strict changes, additions unique to the enabled side, all normalized transcript differences and blind-grade discrepancies for inspection.

Compare disabled and enabled on the same clips. Report wins, losses, ties and an exact two-sided sign test on the discordant pairs for strict recognition as a descriptive check. Also report the covered-name macro average so repeated names do not dominate the interpretation. Counts by group and quietness are descriptive. Repeated speakers, unknown training overlap and repeated names preclude independent-call or production claims. Do not treat a failure to observe control errors as proof of safety.

## Blind review

Use one row per distinct clip and final-text sequence, with an opaque hashed ID. Compare the reference and current field with all finals in order, including empty and split results. Review each row independently before any unblinding. Leave id, reference, current and heard untouched. Enter yes or no in each of correct, harmful, added_entity. Use notes for ambiguity. Only the last four columns may be edited.

* Mark correct if the intended territory or numerical value is unambiguously conveyed. Conventional abbreviations and equivalent spoken forms may pass here. A missing field, wrong value or competing alternative fails. Use no for an empty result.
* Mark harmful for a material false or altered assertion, such as a wrong entity, number, negation or relationship. Omission of the field alone counts as incorrect. An omission that makes a different assertion can also be harmful. An empty result is incorrect with no harmful assertion.
* Mark added_entity if an entity occurs in the transcript without support in the reference. Include substitutions involving proper names, organizations and places outside the CLDR lists. An ordinary abbreviation or same-entity paraphrase does not count. Use no for an empty result.
* Do not consult the vocabulary, audio labels, automatic scores, offer order, provider metadata or replay log when grading. Changes to references, missing rows, duplicated rows and nonbinary decisions are rejected. Blank finals are represented by an empty list or an empty string in a list. Treat these as no, no, no.

The automatic exact outcome stays primary independently of blind reviewer judgments. Neither measurement resolves a possible original corpus labeling error. The supplied independent speech marks do not constitute transcription verification.
