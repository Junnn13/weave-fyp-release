# Weave research evidence

The Weave study evaluates task classification, capability routing and multi-agent execution. Start with the benchmark table for results, the data index for the published records, or the notebook index to inspect the analysis. [Public datasets](datasets/README.md) · [Source attribution and licences](DATA-SOURCES.md) · [APU assessment access](../../APU-ASSESSMENT.md)

## Datasets and evaluations

TRIBE stands for Trigger, Recurrence, Information Dependency, Beneficiary and Execution Complexity. The study began with 194 tasks, split into 154 development tasks and 40 historical diagnostic tasks. The structured development dataset (v2) and its natural-language version (v2b) each contain the same 264 tasks. The complete research collections are retained separately and may be requested by authorised APU academic assessors, subject to applicable source licences and confidentiality requirements.

### Dataset inventory

| Dataset | Full study | Public release |
| --- | ---: | --- |
| Original labelled dataset | 194 tasks | 157 tasks |
| Structured development dataset (v2) | 264 tasks | 89 tasks |
| Naturalised development dataset (v2b) | 264 tasks | 89 tasks |
| Final TRIBE classification benchmark | 40 tasks | 40 tasks |
| Frozen routing benchmark | 40 tasks | Pseudonymised route records |
| Professional-domain evaluation | 45 tasks | Aggregate results |
| Supplementary Trigger annotation study | 45 rating pairs | Pooled agreement matrix |

See the [public dataset index](datasets/README.md) for individual files.

### Evaluation evidence

| Collection | Public evidence |
| --- | --- |
| Original and development datasets | [Collection counts](tables/C4-D01.csv), [source families](tables/C4-D03.csv), [development cross-validation](tables/C4-M02.csv) |
| Historical diagnostic split (40 tasks) | [Classification results](tables/C5-M01.csv), [routing baselines](tables/C5-B01.csv) |
| Final TRIBE classification benchmark (40 tasks) | [Labelled dataset](datasets/final-tribe-40.csv), [model comparison](final-classification.csv), [classical results by dimension](tables/C5-M03.csv) |
| Frozen capability-routing benchmark (40 tasks) | [Router comparison](tables/C5-R01.csv), [results by agent](tables/C5-R03.csv) |
| Professional-domain routing evaluation (45 tasks) | [Results by role](tables/C5-Q01.csv), [results by agent](tables/C5-Q03.csv), [post-hoc experiment](tables/C5-F01.csv) |
| Independent Trigger ratings (45 pairs) | [Agreement scores](tables/C5-K01.csv), [pooled confusion matrix](datasets/trigger-confusion-matrix.csv) |
| Router refinement study (105 development tasks) | [Development comparison](tables/C5-F03.csv) |

The final TRIBE set has 20 OfficeBench and 20 WindowsAgentArena tasks. The SHA-256 checksum of the archival CSV is `b3fe038e0562687acf21bbe08e57b6ec9053b3daca876e3f8f562bd3b3829f8a`. The public export retains the evaluated prompts and labels, links to the verified source revisions and omits the duplicated upstream instructions.

The frozen routing benchmark has five tasks in each of eight reference routes. Its references include researcher judgments and lack independent expert validation. The professional-domain references were proposed with AI assistance and reviewed by the researcher. The Trigger study measures agreement between two annotators on a separate collection. Each evaluation uses a separate population and reference standard.

The application displays a [fixed evaluation summary](../../backend/app/evaluation/evidence/research_evaluation_v1.json). Paths in that summary identify files in the full study archive.

## Notebooks

| Notebook | Replay inputs |
| --- | --- |
| [01 · Data collection and composition](notebooks/01_data_collection_and_composition.ipynb) | Assessor copy |
| [02 · Preprocessing and TRIBE distributions](notebooks/02_preprocessing_and_tribe_distributions.ipynb) | Assessor copy |
| [03 · Exploratory data analysis](notebooks/03_exploratory_data_analysis.ipynb) | Assessor copy |
| [04 · Inter-rater reliability](notebooks/04_inter_rater_reliability.ipynb) | Public pooled counts or assessor rating pairs |
| [05 · TF–IDF and logistic regression](notebooks/05_tf_idf_and_logistic_regression_experiments_code_cell.ipynb) | Public final benchmark results and development cross-validation. Historical recomputation requires the assessor copy. |
| [06 · Keyword and routing baselines](notebooks/06_keyword_and_routing_baselines.ipynb) | Assessor copy |
| [07 · Frozen Router v0.4 benchmark](notebooks/07_frozen_router_v04_benchmark.ipynb) | Public pseudonymised routes or assessor copy |
| [08 · Professional-domain routing](notebooks/08_professional_domain_routing_evaluation.ipynb) | Assessor copy |
| [09 · Router refinement comparisons](notebooks/09_router_refinement_comparisons.ipynb) | Assessor copy |
| [10 · Agent integration and reliability](notebooks/10_agent_integration_and_reliability.ipynb) | Public integration evidence or assessor copy |

Each notebook includes saved outputs from the study. The replay uses saved labels, predictions and test records. It runs offline without retraining models or calling providers. Notebook 05 includes the classifier implementation for inspection. [Implementation screenshot](code_screenshots/SC-05-01.png)

From the repository root, use Python 3.12 to install the notebook dependencies and launch JupyterLab.

```bash
python3.12 -m pip install -r docs/research/notebook-requirements.txt
python3.12 -m jupyterlab docs/research/notebooks
```

Use a fresh kernel for each notebook. After access has been authorised and the inputs have been supplied, extract the assessor bundle outside the public clone to run analyses that require restricted inputs. Set the `WEAVE_ASSESSMENT_BUNDLE` environment variable to that directory before starting JupyterLab. Replayed plots and tables are written to a temporary directory. [Replay input manifest](source_manifest.json)

## Verify the evidence files

From the repository root, compare the published files with the SHA-256 checksums in the [evidence inventory](inventory.json).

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
