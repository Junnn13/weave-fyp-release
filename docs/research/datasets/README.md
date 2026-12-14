# Public datasets

The folders follow the research stages from original labelled tasks through preprocessing, final classification and annotation reliability. The development folders contain the verified public subsets of the full study datasets.

| File | Rows | Study role |
| --- | ---: | --- |
| [automationbench-v1.csv](01_original/automationbench-v1.csv) | 157 | Original v1 subset comprising 124 development rows and 33 historical diagnostic rows. Each row includes a verified upstream task identifier and a link to the source revision. The public copy of row 180 uses a reserved example address. |
| [onet-v2.csv](02_preprocessed/structured/onet-v2.csv) and [onet-v2b.csv](02_preprocessed/naturalised/onet-v2b.csv) | 78 each | The same O*NET concepts in the structured and naturalized development wording. |
| [harvey-v2.csv](02_preprocessed/structured/harvey-v2.csv) and [harvey-v2b.csv](02_preprocessed/naturalised/harvey-v2b.csv) | 5 each | Generic structured and naturalized scenarios from the verified Harvey task families. |
| [forte-v2.csv](02_preprocessed/structured/forte-v2.csv) and [forte-v2b.csv](02_preprocessed/naturalised/forte-v2b.csv) | 6 each | Generic structured and naturalized scenarios from the six verified FORTE tasks. |
| [final-tribe-40.csv](03_final_benchmarks/final-tribe-40.csv) | 40 | All frozen TRIBE evaluation rows in order, with the exact evaluated task wording, labels and references. Upstream URLs are pinned to the verified files and provide the source instructions. The public CSV omits the duplicate upstream instruction column. |
| [trigger-confusion-matrix.csv](04_annotation_reliability/trigger-confusion-matrix.csv) | 9 cells | Pooled confusion matrix across all 45 original rating pairs. Rows are annotator A, columns annotator B. |

The study used the full 264-row collections for development. Results for those collections do not apply to the published subsets. The final TRIBE export preserves the 40 evaluated tasks and labels. Its checksum differs from the archival CSV because it omits the duplicated upstream instructions and links to the verified source revisions. [Source attribution and terms](../DATA-SOURCES.md) · [Research guide](../README.md)
