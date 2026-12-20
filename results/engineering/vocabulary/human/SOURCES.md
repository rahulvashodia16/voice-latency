# Sources and changes

## Google FLEURS English recordings

Google's [FLEURS repository](https://huggingface.co/datasets/google/fleurs/tree/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us) supplies the original recordings and transcript tables. The pinned [dataset card](https://huggingface.co/datasets/google/fleurs/blob/70bb2e84b976b7e960aa89f1c648e09c59f894dd/README.md) declares [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/). A local copy is in sources/FLEURS.md. Credit Alexis Conneau, Min Ma, Simran Khanuja, Yu Zhang, Vera Axelrod, Siddharth Dalmia, Jason Riesa, Clara Rivera and Ankur Bapna, [FLEURS, Few-shot Learning Evaluation of Universal Representations of Speech](https://arxiv.org/abs/2205.12446), 2022. In [section 2 of the paper](https://arxiv.org/pdf/2205.12446), the authors describe three native-speaker recordings per prompt, worker validation, the possibility of rejected readings and 16 kHz audio. Labels derive from the underlying FLORES-101 benchmark. FLEURS en_us is locale-labelled English read speech. This panel does not characterize speakers' nationalities or individual accents.

All three splits came from commit `70bb2e84b976b7e960aa89f1c648e09c59f894dd`. No credential or dataset script was used. The official [tree API](https://huggingface.co/api/datasets/google/fleurs/tree/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us?recursive=true) provides the Git blob IDs for TSVs and the Git LFS SHA256 digests for audio. The local snapshot is sources/fleurs.files.json. All archive digests below were checked against LFS. The table gives standard SHA256 values for all six files.

| Upstream file under data/en_us | SHA256 |
|---|---|
| audio/dev.tar.gz | 2658fda72f199e12676ecac9415094667a4e14e149b146e568ea00b2a2f0954c |
| audio/test.tar.gz | d9c2e37b41aacd41bc283554a0a82b5476b36887049774ecb2819dcaaa55a356 |
| audio/train.tar.gz | 5f4491948c2bd29ac00f4b8afae2378f0a1dcdde4041b5cd284a80dff01fa9f5 |
| dev.tsv | 9d57ee7e91e9d4c92edb39f6bbea668ef8dc2a3ff96eb510d5580b2ad05d17ec |
| test.tsv | 74c046239374deeb60fa63f258f907388093a32bcaa3140965f70ef05c79f7ca |
| train.tsv | 3ccfc83672cc03a835143e325abb38b4163e3a21725bc1a7d1165bc309b95852 |

Changes are limited to selection, neutral filenames, metadata removal and conversion from 16 kHz mono float32 WAV to mono 16-bit signed little-endian PCM WAV at the same rate. Conversion multiplies each sample by 32768, rounds to nearest with ties to even and saturates to [−32768, 32767]. No resampling, normalization, denoising or cutting was applied. The script reads only the selected members from each stream and never extracts tar paths to disk. Source IDs, source split, table line, immutable member SHA256, WAV SHA256 and raw PCM SHA256 are retained in private/reference.json. Reference strings preserve the raw English text in the TSV. Preserve these credits, license links and change details with any redistribution.

## Independent vocabulary

Unicode [CLDR 47](https://cldr.unicode.org/index/downloads/cldr-47) was released in March 2025. The annotated Git tag resolved to commit `2ef784e3a4168bc2a43cd1b5b9839b6636f5899c`. The population estimates come from [supplementalData.xml](https://github.com/unicode-org/cldr/blob/2ef784e3a4168bc2a43cd1b5b9839b6636f5899c/common/supplemental/supplementalData.xml). Default English names come from [en.xml](https://github.com/unicode-org/cldr/blob/2ef784e3a4168bc2a43cd1b5b9839b6636f5899c/common/main/en.xml). These are CLDR estimates and display names. They may differ from contemporary census rankings or UN lists. Sort all 258 territoryInfo entries by descending integer population, breaking ties by increasing territory code. Take the first 100 default en.xml display names verbatim, ignoring all alt fields. No variants were added or removed in response to the corpus.

Copyright © 2004–2025 Unicode, Inc. These data are supplied under the [Unicode License v3](https://github.com/unicode-org/cldr/blob/2ef784e3a4168bc2a43cd1b5b9839b6636f5899c/LICENSE). The exact required copyright and permission notice is bundled in sources/LICENSE. Preserve it with the vocabulary and any associated extracts. The derivation and the input digests are in freeze.py. Public tag and commit metadata are in sources/cldr.tag.json and sources/cldr.ref.json.

| Input | SHA256 |
|---|---|
| en.xml | cdb3d09f4d5cd206616a57cc8a8cb54c458c6678758c59b8b817125fe2dfb147 |
| supplementalData.xml | 3fb813039e4ab5041afc78c27fe35704b48e114513f008722e3e366473ed10b4 |
| LICENSE | b4c0ae8ef04f7059f96ce5bbe0467f9fe6f6d81bbe13517701dfeb961fb4d0b6 |

The fixed catalog file is 894 bytes. Its SHA256 is `3517e08c665b5799bf3c73261653a9e72ab60f6821706390976523ec047466fa`.
