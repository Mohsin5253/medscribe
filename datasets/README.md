# MedScribe disease & medicine datasets

Two clean datasets that join on `disease_id` (MONDO ID). Built 2026-11-24.

```python
import pandas as pd
diseases = pd.read_csv("datasets/diseases.csv")
meds = pd.read_csv("datasets/disease_medicines.csv")
meds[meds.disease_name == "type 2 diabetes mellitus"]
```

## 1. `diseases.csv` — 23,268 human diseases

Source: **MONDO Disease Ontology** (release 2026-11-03, CC BY 4.0). One row per disease; obsolete and animal-only terms are removed.

| Column | Meaning |
|---|---|
| disease_id | MONDO ID, the primary key (e.g. `MONDO:0005148`) |
| disease_name | Preferred name |
| medicine_count | Number of approved medicines in `disease_medicines.csv` (2,081 diseases have ≥ 1) |
| definition | Text definition |
| synonyms / related_terms | Alternative names, `|`-separated |
| parent_categories | Direct parent diseases |
| in_rare_disease_registry | `yes` if MONDO's rare subset (Orphanet/GARD) lists it. Some common infections, e.g. malaria and TB, are listed too |
| is_grouping | `yes` for umbrella categories |
| icd10cm, icd10_who, icd11_foundation, icd9, mesh, umls, omim, orphanet, doid, snomedct, ncit, efo, gard | Cross-reference codes |

## 2. `disease_medicines.csv`: 16,873 approved disease → medicine pairs

Covers 2,081 diseases and 2,933 medicines. **Only approved indications** are included. Every `disease_id` exists in `diseases.csv`, and there are no duplicate pairs.

| Column | Meaning |
|---|---|
| disease_id / disease_name | Links to `diseases.csv` |
| drug_name | Generic name. US/international name pairs are merged, e.g. Salbutamol (albuterol), Rifampicin (rifampin) |
| drugbank_id / chembl_id | Drug identifiers (at least one is always present) |
| therapy_type | `disease-modifying` / `symptomatic`, where PharmacotherapyDB classifies it |
| first_approval_year | First approval year of the drug (ChEMBL) |
| sources | Which sources list this pair |
| source_count | How many sources agree. 4,256 pairs have ≥ 2. Sort by this to show the best-supported medicines first |
| regulatory_refs | Evidence types behind ChEMBL's approval: DailyMed / FDA / EMA / ATC / ClinicalTrials |

### Sources merged

| Source | Pairs contributed | Notes |
|---|---|---|
| ChEMBL 37 (EMBL-EBI, 2026) | 6,910 | `drug_indication` with `max_phase_for_ind = 4`; current, so it includes drugs like semaglutide and tirzepatide |
| PrimeKG (Harvard) | 10,468 | `indication` edges (from DrugBank + DrugCentral) |
| repoDB | 4,016 | Approved indications derived from DrugCentral |
| PharmacotherapyDB | 1,145 | Physician-curated, with disease-modifying vs symptomatic labels |

## Folder layout

- `raw/`: the original downloads, gitignored. These are `chembl_37_sqlite.tar.gz` (5.76 GB, SHA-256 verified) and `primekg_kg.csv` (982 MB, 8,100,498 rows).
- `work/`: intermediate extracts. `unmapped_indications.csv` lists about 4,000 source rows whose condition isn't a MONDO disease. They're mostly symptoms and procedures ("pain", "vaccination", "hemorrhage").
- `scripts/`: the pipeline:
  - `build_diseases.py`
  - `build_disease_medicines.py`
  - `extract_primekg.py`
  - `merge_datasets.py`, which rebuilds both final files with `python scripts/merge_datasets.py datasets`

## Limitations

- These are labelled indications, **not prescribing or dosing advice**. Show them as reference information in a patient-facing app.
- Generic names only. Indian brand names would need a separate mapping.
- Symptom-only conditions (pain, fever, cough) aren't in the diseases list. See `work/unmapped_indications.csv`.
- Licences: MONDO CC BY 4.0, ChEMBL CC BY-SA 3.0. Check PrimeKG's and repoDB's terms before commercial redistribution.
