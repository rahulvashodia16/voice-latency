# Public source and attribution

The recordings and assigned texts come from [Google FLEURS en_us](https://huggingface.co/datasets/google/fleurs/tree/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us) at commit `70bb2e84b976b7e960aa89f1c648e09c59f894dd`. The publisher's [dataset card](https://huggingface.co/datasets/google/fleurs/blob/70bb2e84b976b7e960aa89f1c648e09c59f894dd/README.md) identifies [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/) as the license.

Credit Alexis Conneau, Min Ma, Simran Khanuja, Yu Zhang, Vera Axelrod, Siddharth Dalmia, Jason Riesa, Clara Rivera and Ankur Bapna, [FLEURS, Few-shot Learning Evaluation of Universal Representations of Speech](https://arxiv.org/abs/2205.12446), 2022. The [paper](https://arxiv.org/pdf/2205.12446) describes readings by native speakers and a validation pass. The text source is the FLORES-101 benchmark. This subset uses assigned public read-speech labels. The locale label cannot establish a reader's individual accent or location.

Changes were limited to selection, neutral file naming, removing container metadata, quantizing 16 kHz mono float32 to signed little-endian PCM16 at the same rate and adding derived quantity annotations. Conversion multiplies by 32768, rounds to nearest with ties to even and saturates to [−32768, 32767]. No gain, denoising, trimming or resampling is applied to the source panel. The labels retain the corpus text. Preserve this attribution, source, license and change notice with any distribution of derived material.

## Offline source cache

Use the following six files from the pinned publisher revision. Save them under their direct basenames in one local folder. Source hashes are SHA256. The kit never downloads anything. The program rejects a changed file before parsing it. The archives are read as streams. Tar member paths are never extracted.

| File | SHA256 |
|---|---|
| [dev.tsv](https://huggingface.co/datasets/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us/dev.tsv) | 9d57ee7e91e9d4c92edb39f6bbea668ef8dc2a3ff96eb510d5580b2ad05d17ec |
| [test.tsv](https://huggingface.co/datasets/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us/test.tsv) | 74c046239374deeb60fa63f258f907388093a32bcaa3140965f70ef05c79f7ca |
| [train.tsv](https://huggingface.co/datasets/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us/train.tsv) | 3ccfc83672cc03a835143e325abb38b4163e3a21725bc1a7d1165bc309b95852 |
| [dev.tar.gz](https://huggingface.co/datasets/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us/audio/dev.tar.gz) | 2658fda72f199e12676ecac9415094667a4e14e149b146e568ea00b2a2f0954c |
| [test.tar.gz](https://huggingface.co/datasets/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us/audio/test.tar.gz) | d9c2e37b41aacd41bc283554a0a82b5476b36887049774ecb2819dcaaa55a356 |
| [train.tar.gz](https://huggingface.co/datasets/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us/audio/train.tar.gz) | 5f4491948c2bd29ac00f4b8afae2378f0a1dcdde4041b5cd284a80dff01fa9f5 |
