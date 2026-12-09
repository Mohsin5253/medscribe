"""Merge four approved-indication sources into two clean, joinable datasets.

Inputs (paths relative to medscribe/datasets):
  work/mondo_diseases.csv                   MONDO disease list (from build_diseases.py)
  work/repodb_pharmacotherapydb_pairs.csv   repoDB + PharmacotherapyDB pairs (from build_disease_medicines.py)
  work/primekg_indications.csv              PrimeKG 'indication' edges (from extract_primekg.py)
  work/chembl37_drug_indications_phase4.csv ChEMBL 37 drug_indication rows, max_phase_for_ind = 4
  work/chembl37_molecules.csv               ChEMBL 37 molecule names

Outputs:
  diseases.csv           one row per disease (MONDO ID), with medicine_count
  disease_medicines.csv  one row per (disease, medicine); every disease_id exists in diseases.csv
  work/unmapped_indications.csv  source rows whose disease could not be mapped to MONDO (for review)
"""
import os
import re
import sys
from collections import defaultdict

import pandas as pd

base = sys.argv[1] if len(sys.argv) > 1 else "."
P = lambda *p: os.path.join(base, *p)

dis = pd.read_csv(P("work", "mondo_diseases.csv"), dtype=str).fillna("")
mondo_ids = set(dis.disease_id)
name_of = dict(zip(dis.disease_id, dis.disease_name))


def split(v):
    return [x for x in v.split(" | ") if x]


def norm_name(s):
    s = s.lower().strip()
    s = re.sub(r"[\s\-_,]+", " ", s)
    return s


# lookup tables: xref -> MONDO ids, name/synonym -> MONDO ids
xref = defaultdict(set)
for col, prefix in [("efo", "EFO"), ("mesh", "MESH"), ("doid", "DOID"), ("orphanet", "Orphanet"),
                    ("umls", "UMLS"), ("omim", "OMIM"), ("ncit", "NCIT")]:
    for mid, vals in zip(dis.disease_id, dis[col]):
        for v in split(vals):
            xref[f"{prefix}:{v}"].add(mid)
names = defaultdict(set)
for mid, nm, syn in zip(dis.disease_id, dis.disease_name, dis.synonyms):
    for x in [nm] + split(syn):
        names[norm_name(x)].add(mid)


def map_by_name(*cands):
    for c in cands:
        if c and norm_name(c) in names:
            return names[norm_name(c)]
    return set()


# same drug under US (USAN) and international (INN) names across sources -> one key + display name
ALIASES = {"rifampin": "rifampicin", "albuterol": "salbutamol", "acetylsalicylic acid": "aspirin",
           "acetaminophen": "paracetamol", "glyburide": "glibenclamide", "meperidine": "pethidine",
           "cyclosporine": "ciclosporin", "lidocaine": "lignocaine"}
DISPLAY = {"rifampicin": "Rifampicin", "salbutamol": "Salbutamol", "aspirin": "Aspirin",
           "paracetamol": "Paracetamol (acetaminophen)", "glibenclamide": "Glibenclamide (glyburide)",
           "pethidine": "Pethidine (meperidine)", "ciclosporin": "Ciclosporin (cyclosporine)",
           "lignocaine": "Lidocaine"}


def drug_key(name):
    k = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
    return ALIASES.get(k, k)


pairs = []      # dicts: disease_id, drug_key, drug_name, drugbank_id, chembl_id, therapy_type, source, chembl_refs
unmapped = []

# 1) existing repoDB + PharmacotherapyDB table
old = pd.read_csv(P("work", "repodb_pharmacotherapydb_pairs.csv"), dtype=str).fillna("")
for r in old.itertuples():
    if r.disease_id not in mondo_ids:
        unmapped.append({"source": r.sources, "disease": r.source_disease_name, "codes": r.source_disease_codes, "drug": r.drug_name})
        continue
    for src in split(r.sources):
        pairs.append(dict(disease_id=r.disease_id, drug_key=drug_key(r.drug_name), drug_name=r.drug_name,
                          drugbank_id=r.drugbank_id, chembl_id="", therapy_type=r.therapy_type, source=src, chembl_refs=""))

# 2) PrimeKG
pk = pd.read_csv(P("work", "primekg_indications.csv"), dtype=str).fillna("")
for r in pk.itertuples():
    ids = [i for i in split(r.mondo_ids) if i in mondo_ids]
    if len(ids) > 1:  # grouped node: prefer the member whose name matches the node name
        named = [i for i in ids if norm_name(name_of[i]) == norm_name(r.primekg_disease_name)]
        ids = named or ids
    if not ids:
        ids = sorted(map_by_name(r.primekg_disease_name))
    if not ids:
        unmapped.append({"source": "PrimeKG", "disease": r.primekg_disease_name, "codes": r.mondo_ids, "drug": r.drug_name})
        continue
    for mid in ids:
        pairs.append(dict(disease_id=mid, drug_key=drug_key(r.drug_name), drug_name=r.drug_name,
                          drugbank_id=r.drugbank_id, chembl_id="", therapy_type="", source="PrimeKG", chembl_refs=""))

# 3) ChEMBL 37 (approved indications only); salts collapse to their parent molecule
mol = pd.read_csv(P("work", "chembl37_molecules.csv"), dtype=str).fillna("")
mol_name = dict(zip(mol.molecule_chembl_id, mol.pref_name))
first_approval = dict(zip(mol.molecule_chembl_id, mol.first_approval))
ch = pd.read_csv(P("work", "chembl37_drug_indications_phase4.csv"), dtype=str).fillna("")
for r in ch.itertuples():
    cid = r.parent_molecule_chembl_id or r.molecule_chembl_id
    dname = mol_name.get(cid) or mol_name.get(r.molecule_chembl_id, "")
    if not dname:
        continue  # unnamed research codes are not usable as medicine names
    if r.efo_id.startswith("MONDO:") and r.efo_id in mondo_ids:
        ids = {r.efo_id}
    else:
        ids = (xref.get(r.efo_id, set()) | xref.get(f"MESH:{r.mesh_id}", set())) & mondo_ids
    if not ids:
        ids = map_by_name(r.efo_term, r.mesh_heading)
    if not ids:
        unmapped.append({"source": "ChEMBL", "disease": r.efo_term or r.mesh_heading, "codes": f"{r.efo_id} {r.mesh_id}", "drug": dname})
        continue
    for mid in sorted(ids):
        pairs.append(dict(disease_id=mid, drug_key=drug_key(dname), drug_name=dname, drugbank_id="",
                          chembl_id=cid, therapy_type="", source="ChEMBL", chembl_refs=r.ref_types))

df = pd.DataFrame(pairs)

# one canonical display name + IDs per drug_key across sources
def pick_name(names_):
    titled = [n for n in names_ if n and not n.isupper()]
    n = sorted(titled, key=len)[0] if titled else sorted(names_, key=len)[0]
    return n if not n.isupper() else n.capitalize()

drug_info = df.groupby("drug_key").agg(
    drug_name=("drug_name", lambda s: pick_name(list(set(s)))),
    drugbank_id=("drugbank_id", lambda s: " | ".join(sorted({x for x in s if x}))),
    chembl_id=("chembl_id", lambda s: " | ".join(sorted({x for x in s if x}))),
)
join = lambda s: " | ".join(sorted({x for v in s for x in split(v)}))
out = df.groupby(["disease_id", "drug_key"], as_index=False).agg(
    therapy_type=("therapy_type", join),
    sources=("source", join),
    regulatory_refs=("chembl_refs", join),
)
out = out.join(drug_info, on="drug_key")
out["drug_name"] = [DISPLAY.get(k, n) for k, n in zip(out.drug_key, out.drug_name)]
out["source_count"] = out.sources.str.count(r"\|") + 1
out["first_approval_year"] = out.chembl_id.map(lambda c: first_approval.get(split(c)[0], "") if c else "")
out["disease_name"] = out.disease_id.map(name_of)
out = out[["disease_id", "disease_name", "drug_name", "drugbank_id", "chembl_id", "therapy_type",
           "first_approval_year", "sources", "source_count", "regulatory_refs"]]
out = out.sort_values(["disease_name", "source_count", "drug_name"], ascending=[True, False, True],
                      key=lambda s: s.str.lower() if s.dtype == object else s)
out.to_csv(P("disease_medicines.csv"), index=False)

counts = out.groupby("disease_id").size()
d2 = dis.copy()
d2.insert(2, "medicine_count", d2.disease_id.map(counts).fillna(0).astype(int))
d2.to_csv(P("diseases.csv"), index=False)

pd.DataFrame(unmapped).drop_duplicates().to_csv(P("work", "unmapped_indications.csv"), index=False)

print(f"diseases: {len(d2)} ({(d2.medicine_count > 0).sum()} with medicines)")
print(f"disease-medicine pairs: {len(out)}; medicines: {out.drug_name.nunique()}")
print("pairs by source:", {s: int(out.sources.str.contains(s).sum()) for s in ["ChEMBL", "PrimeKG", "repoDB", "PharmacotherapyDB"]})
print("pairs confirmed by 2+ sources:", int((out.source_count >= 2).sum()))
print("unmapped source rows:", len(pd.DataFrame(unmapped).drop_duplicates()))
