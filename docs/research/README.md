# Saved research evidence

This collection preserves saved aggregate results. Open the notebooks in a Jupyter-compatible viewer to inspect their existing cells and outputs, or read the CSVs and PNGs directly. The included notebooks require restricted research inputs to execute. The provider and benchmark runs were captured separately and are not rerun by the release setup.

[inventory.json](inventory.json) records each admitted research file, its original research path and SHA-256. To verify the saved artifacts from the repository root:

```bash
python3 - <<'PY'
from hashlib import sha256
from json import loads
from pathlib import Path

root = Path("docs/research")
for filename, record in loads((root / "inventory.json").read_text()).items():
    assert sha256((root / filename).read_bytes()).hexdigest() == record["sha256"], filename
print("Saved research files verified.")
PY
```

## Collection boundaries

| Collection | Evidence |
| --- | --- |
| Original 194 records, v1 development 154, historical diagnostic 40, later v2 and v2b development 264 each | [Collection counts](tables/C4-D01.csv), [source-family counts](tables/C4-D03.csv), [development cross-validation](tables/C4-M02.csv), [historical classification](tables/C5-M01.csv), [historical routing baselines](tables/C5-B01.csv) |
| Later locked 40-task TRIBE classification benchmark | [Saved comparison](final-classification.csv), [classical per-dimension results](tables/C5-M03.csv), [implementation notebook](notebooks/05_tf_idf_and_logistic_regression_experiments_code_cell.ipynb) and [implementation screenshot](code_screenshots/SC-05-01.png) |
| Separate frozen 40-task capability routing benchmark | [Condition comparison](tables/C5-R01.csv), [per-agent metrics](tables/C5-R03.csv), [routing notebook](notebooks/07_frozen_router_v04_benchmark.ipynb) |
| Supplementary 45-task professional-domain evaluation | [Aggregate by role](tables/C5-Q01.csv), [per-agent metrics](tables/C5-Q03.csv), [professional-domain notebook](notebooks/08_professional_domain_routing_evaluation.ipynb), [post-hoc comparison](tables/C5-F01.csv) |
| Supplementary independent Trigger ratings (45 pairs) | [Aggregate agreement](tables/C5-K01.csv), [confusion matrix](figures/C5-K02.png), [reliability notebook](notebooks/04_inter_rater_reliability.ipynb) |
| Router refinement development comparison | [Saved 105-row development comparison](tables/C5-F03.csv) |

The final TRIBE set used 20 OfficeBench and 20 WindowsAgentArena tasks. Its recorded dataset digest is `b3fe038e0562687acf21bbe08e57b6ec9053b3daca876e3f8f562bd3b3829f8a`. The frozen routing set is separately stratified across eight reference routes, with five tasks per route. The routing references include researcher judgments and are not independently expert-validated. The Trigger result represents agreement between two annotators on another collection. These populations and metrics should be reported separately.

The app's [fixed research summary](../../backend/app/evaluation/evidence/research_evaluation_v1.json) preserves the original aggregate bytes. Its source-path strings refer to files in the full retained research record. The table above maps those results to this release's aggregate evidence.

## Source terms and access

The release includes project-authored aggregates and source links. Row-level redistribution would require checking the exact upstream revision, license scope, attribution or notices, adaptation provenance, and professional confidentiality. Contact the project owner for assessment access to the restricted study record, including the record-level source register and the six unresolved provenance mappings. Upstream access is available under each source's own terms.

| Source family | Terms or access route and release decision |
| --- | --- |
| Reddit | The public user agreement describes contributors' ownership and Reddit's license. Individual posts and extracted or adapted rows are withheld. [Reddit User Agreement](https://redditinc.com/policies/user-agreement) |
| AutomationBench | Zapier-authored materials are MIT-licensed with scope exclusions for represented third-party schemas. Task rows are withheld in this release. [AutomationBench license](https://github.com/zapier/AutomationBench/blob/main/LICENSE) |
| O*NET | O*NET OnLine and the database describe CC BY 4.0 coverage with exceptions and attribution conditions. Adapted records are withheld. [O*NET OnLine license](https://www.onetonline.org/help/license) |
| Harvey Legal Agent Benchmark | The repository license is MIT. Task and document rights must be checked at the source revision. No documents, rubrics or adapted task rows are distributed here. [Harvey LAB license](https://github.com/harveyai/harvey-labs/blob/main/LICENSE) |
| FORTE | The repository license is MIT. Task environment documents may carry separate terms. Record-level redistribution permission for this release is unconfirmed. [FORTE repository](https://github.com/AGI-Eval-Official/FORTE) |
| CRMArena-Pro | Use the Salesforce dataset listing to obtain the upstream records under its terms. The Weave adaptations and Salesforce rows are withheld. [Salesforce dataset](https://huggingface.co/datasets/Salesforce/CRMArenaPro) |
| WorkArena++ | The repository license is Apache 2.0. ServiceNow instance access and any third-party source material have separate terms. Rows are withheld. [WorkArena license](https://github.com/ServiceNow/WorkArena/blob/main/LICENSE) |
| TheAgentCompany | The benchmark repository uses the MIT license. Task records, separate environment backups and third-party artifacts are withheld. [TheAgentCompany repository](https://github.com/TheAgentCompany/TheAgentCompany) |
| OfficeBench | The repository license is Apache 2.0. Obtain upstream materials directly and check record-level terms. The final TRIBE benchmark's derived records are withheld. [OfficeBench repository](https://github.com/zlwang-cs/OfficeBench) |
| WindowsAgentArena | The benchmark repository uses the MIT license. The final TRIBE records are withheld. Microsoft software and separately linked content have their own terms. [WindowsAgentArena license](https://github.com/microsoft/WindowsAgentArena/blob/main/LICENSE) |
| Professional records and Trigger labels | The release carries aggregates only. Task wording, client information, individual ratings, adjudications, workbooks, and record-level predictions remain in the restricted study record. |

The full notebook replay bundle, browser captures with retained task history, internal reports, raw provider logs, private benchmark rows, upstream source documents and archive files are held outside this repository. Connecting to a current provider will produce current results and cannot recover the exact captured responses. The project owner provides source access for assessment and has not granted a general code license. Third-party components retain their own terms.
