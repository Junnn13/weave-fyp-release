"""Offline evidence utilities. Inputs are copies/projections of saved project records."""

from pathlib import Path
import json, hashlib, os, tempfile
import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from IPython.display import display, Markdown, Image, Code

BASE = next(
    p
    for p in [Path.cwd(), *Path.cwd().parents]
    if (p / "source_manifest.json").exists()
)
assessment = os.environ.get("WEAVE_ASSESSMENT_BUNDLE")
if assessment:
    BASE = Path(assessment).expanduser().resolve()
SOURCES = BASE / "sources"
OUTPUT = Path(tempfile.mkdtemp(prefix="weave-notebook-"))
(OUTPUT / "tables").mkdir()
(OUTPUT / "figures").mkdir()
DIMS = [
    "Trigger",
    "Recurrence",
    "Information_Dependency",
    "Beneficiary",
    "Execution_Complexity",
]
plt.rcParams.update(
    {
        "font.size": 11,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "figure.dpi": 120,
        "savefig.dpi": 300,
        "font.family": "DejaVu Sans",
    }
)


def read(name):
    p = SOURCES / name
    if not p.is_file():
        raise FileNotFoundError(
            f"{name} is required for this cell. Request the authorised assessor "
            "bundle and set WEAVE_ASSESSMENT_BUNDLE to its extracted directory."
        )
    if p.suffix == ".csv":
        return pd.read_csv(p, keep_default_na=False)
    if p.suffix == ".jsonl":
        return pd.DataFrame(
            [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
        )
    return json.loads(p.read_text())


def truth(s):
    return s.astype(str).str.lower().isin(["true", "1"])


def route(s):
    if isinstance(s, list):
        return tuple(str(x).lower() for x in s)
    s = str(s).strip()
    if s.startswith("["):
        return tuple(str(x).lower() for x in json.loads(s))
    if s.lower() in ["", "empty", "none"]:
        return ()
    return tuple(x.strip().lower() for x in s.replace("→", "->").split("->"))


def close(a, b):
    assert np.isclose(a, b, rtol=1e-9, atol=1e-10), (a, b)


def start(name):
    global NOTEBOOK, RECORDS
    NOTEBOOK = name
    RECORDS = []


def record(eid, title, sources, chapter, section, files, values, warning):
    RECORDS.append(
        dict(
            evidence_id=eid,
            chapter=chapter,
            subsection=section,
            title=title,
            source_files="; ".join(sources),
            notebook=NOTEBOOK,
            cell_or_section=eid,
            generated_image_filename="; ".join(files),
            screenshot_filename="",
            key_values=values,
            limitations=warning,
        )
    )
    (OUTPUT / "tables" / f"{NOTEBOOK}.index.json").write_text(
        json.dumps(RECORDS, indent=2)
    )


def table(eid, title, df, sources, chapter, section, warning=""):
    print(eid + " — " + title)
    display(df)
    filename = f"tables/{eid}.csv"
    df.to_csv(OUTPUT / filename, index=False)
    record(
        eid,
        title,
        sources,
        chapter,
        section,
        [filename],
        df.to_json(orient="records"),
        warning,
    )


def figure(eid, title, fig, sources, chapter, section, values, warning=""):
    fig.suptitle(eid + " — " + title, fontsize=13)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    files = []
    for ext in ["png", "pdf"]:
        name = f"figures/{eid}.{ext}"
        fig.savefig(OUTPUT / name, bbox_inches="tight")
        files.append(name)
    display(Image(filename=str(OUTPUT / files[0])))
    plt.close(fig)
    record(eid, title, sources, chapter, section, files, values, warning)


def bars(
    eid,
    title,
    series,
    sources,
    chapter,
    section,
    values,
    warning="",
    ylabel="Count",
    limit=None,
):
    fig, ax = plt.subplots(figsize=(9, 4.8))
    series.plot.bar(
        ax=ax,
        color=(
            ["#275D80", "#3D8E8A", "#D49936", "#8064A2"][: len(series)]
            if len(series) <= 4
            else "#275D80"
        ),
        rot=0,
    )
    ax.set_ylabel(ylabel)
    ax.set_xlabel("")
    ax.tick_params(axis="x", labelsize=9)
    if limit:
        ax.set_ylim(*limit)
    for c in ax.containers:
        ax.bar_label(c, fmt="%.3g", padding=3, fontsize=10)
    figure(eid, title, fig, sources, chapter, section, values, warning)


def verify_sources():
    m = json.loads((BASE / "source_manifest.json").read_text())
    for x in m:
        assert (
            hashlib.sha256((BASE / x["packaged_path"]).read_bytes()).hexdigest()
            == x["packaged_sha256"]
        ), x["source"]
    print(
        f"Verified {len(m)} packaged source hashes. Offline analysis; no provider calls."
    )
