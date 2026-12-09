"""Build disease -> approved medicine pairs, keyed to MONDO disease IDs.

Sources:
  - repoDB (approved drug-indication pairs derived from DrugCentral; UMLS-coded diseases)
  - PharmacotherapyDB / Hetionet indications (physician-curated; DOID-coded diseases;
    DM = disease-modifying, SYM = symptomatic)

Usage: python build_disease_medicines.py diseases.csv repodb.csv pharmacotherapydb.tsv out.csv
"""
import sys
from collections import defaultdict

import pandas as pd

DISEASES, REPODB, PHARMA, OUT = sys.argv[1:5]

dis = pd.read_csv(DISEASES, dtype=str).fillna("")
name_of = dict(zip(dis.disease_id, dis.disease_name))
umls_to_mondo, doid_to_mondo, name_to_mondo = defaultdict(set), defaultdict(set), defaultdict(set)
for mid, nm, syn in zip(dis.disease_id, dis.disease_name, dis.synonyms):
    for x in [nm] + [y for y in syn.split(" | ") if y]:
        name_to_mondo[x.lower().strip()].add(mid)
for mid, umls, doid in zip(dis.disease_id, dis.umls, dis.doid):
    for c in filter(None, umls.split(" | ")):
        umls_to_mondo[c].add(mid)
    for d in filter(None, doid.split(" | ")):
        doid_to_mondo[f"DOID:{d}"].add(mid)

records = []

# repoDB: approved only (excludes terminated / withdrawn / suspended trials)
rdb = pd.read_csv(REPODB, dtype=str).fillna("")
rdb = rdb[rdb.status == "Approved"]
for r in rdb.itertuples():
    mids = sorted(umls_to_mondo.get(r.ind_id, []) or name_to_mondo.get(r.ind_name.lower().strip(), [])) or [""]
    for mid in mids:
        records.append({
            "disease_id": mid,
            "source_disease_name": r.ind_name,
            "source_disease_code": f"UMLS:{r.ind_id}",
            "disease_type": r.sem_type,
            "drug_name": r.drug_name,
            "drugbank_id": r.drug_id,
            "therapy_type": "",
            "source": "repoDB",
        })

# PharmacotherapyDB
ph = pd.read_csv(PHARMA, sep="\t", dtype=str).fillna("")
cat = {"DM": "disease-modifying", "SYM": "symptomatic", "NOT": "not indicated"}
ph = ph[ph.category.isin(["DM", "SYM"])]
for r in ph.itertuples():
    mids = sorted(doid_to_mondo.get(r.doid_id, []) or name_to_mondo.get(r.disease.lower().strip(), [])) or [""]
    for mid in mids:
        records.append({
            "disease_id": mid,
            "source_disease_name": r.disease,
            "source_disease_code": r.doid_id,
            "disease_type": "",
            "drug_name": r.drug,
            "drugbank_id": r.drugbank_id,
            "therapy_type": cat[r.category],
            "source": "PharmacotherapyDB",
        })

df = pd.DataFrame(records)
# key a pair by MONDO id when mapped, else by the source code
df["_key"] = df.disease_id.where(df.disease_id != "", df.source_disease_code)


def join(vals):
    return " | ".join(sorted({v for v in vals if v}))


out = (
    df.groupby(["_key", "drugbank_id"], as_index=False)
    .agg(
        disease_id=("disease_id", "first"),
        source_disease_name=("source_disease_name", join),
        source_disease_codes=("source_disease_code", join),
        disease_type=("disease_type", join),
        drug_name=("drug_name", "first"),
        therapy_type=("therapy_type", join),
        sources=("source", join),
    )
)
out["disease_name"] = out.disease_id.map(name_of).fillna("")
out.loc[out.disease_name == "", "disease_name"] = out.source_disease_name.str.split(" | ", regex=False).str[0]
out["mapped_to_mondo"] = (out.disease_id != "").map({True: "yes", False: "no"})
out["approval_status"] = "approved"
out = out[[
    "disease_id", "disease_name", "drug_name", "drugbank_id", "therapy_type",
    "approval_status", "disease_type", "source_disease_name", "source_disease_codes",
    "sources", "mapped_to_mondo",
]].sort_values(["disease_name", "drug_name"], key=lambda s: s.str.lower())
out.to_csv(OUT, index=False)
print(f"wrote {len(out)} disease-medicine pairs; "
      f"{out.disease_name.nunique()} diseases, {out.drugbank_id.nunique()} drugs; "
      f"mapped to MONDO: {(out.mapped_to_mondo == 'yes').mean():.1%}")
