"""Parse MONDO (OBO) into a flat diseases CSV.

Usage: python build_diseases.py mondo.obo out/diseases.csv
"""
import csv
import re
import sys
from collections import defaultdict

OBO, OUT = sys.argv[1], sys.argv[2]

XREF_PREFIXES = {
    "ICD10CM": "icd10cm",
    "ICD10WHO": "icd10_who",
    "icd11.foundation": "icd11_foundation",
    "ICD9": "icd9",
    "MESH": "mesh",
    "UMLS": "umls",
    "OMIM": "omim",
    "Orphanet": "orphanet",
    "DOID": "doid",
    "SCTID": "snomedct",
    "NCIT": "ncit",
    "EFO": "efo",
    "GARD": "gard",
}
NON_HUMAN_ROOT = "MONDO:0005583"  # non-human animal disease
DISEASE_ROOT = "MONDO:0000001"    # disease


def parse(path):
    terms, cur, in_term = [], None, False
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if line.startswith("["):
                if cur and in_term:
                    terms.append(cur)
                in_term = line == "[Term]"
                cur = defaultdict(list)
                continue
            if not in_term or not line or ":" not in line:
                continue
            key, val = line.split(":", 1)
            cur[key].append(val.strip())
    if cur and in_term:
        terms.append(cur)
    return terms


def unquote(s):
    m = re.match(r'"((?:[^"\\]|\\.)*)"', s)
    return m.group(1).replace('\\"', '"') if m else s


terms = parse(OBO)
by_id = {}
parents = {}
for t in terms:
    tid = t["id"][0]
    if t.get("is_obsolete", ["false"])[0] == "true":
        continue
    by_id[tid] = t
    parents[tid] = [p.split()[0] for p in t.get("is_a", []) if p.startswith("MONDO:")]


def ancestors(tid, memo={}):
    if tid in memo:
        return memo[tid]
    seen, stack = set(), list(parents.get(tid, []))
    while stack:
        p = stack.pop()
        if p in seen:
            continue
        seen.add(p)
        stack.extend(parents.get(p, []))
    memo[tid] = seen
    return seen


rows = []
for tid, t in by_id.items():
    anc = ancestors(tid)
    if tid != DISEASE_ROOT and DISEASE_ROOT not in anc:
        continue  # not a disease (e.g. qualifiers)
    if tid == NON_HUMAN_ROOT or NON_HUMAN_ROOT in anc:
        continue  # animal-only diseases
    xrefs = defaultdict(set)
    for x in t.get("xref", []):
        ref = x.split(" ", 1)[0]
        if ":" not in ref:
            continue
        pre, local = ref.split(":", 1)
        col = XREF_PREFIXES.get(pre)
        if col:
            xrefs[col].add(local)
    exact = sorted({unquote(s) for s in t.get("synonym", []) if " EXACT" in s})
    related = sorted({unquote(s) for s in t.get("synonym", []) if " RELATED" in s or " NARROW" in s})
    subsets = set(t.get("subset", []))
    defn = unquote(t["def"][0]) if t.get("def") else ""
    parent_names = [by_id[p]["name"][0] for p in parents.get(tid, []) if p in by_id]
    rows.append({
        "disease_id": tid,
        "disease_name": t["name"][0],
        "definition": defn,
        "synonyms": " | ".join(exact),
        "related_terms": " | ".join(related),
        "parent_categories": " | ".join(parent_names),
        "in_rare_disease_registry": "yes" if "rare" in subsets else "no",
        "is_grouping": "yes" if "disease_grouping" in subsets else "no",
        **{col: " | ".join(sorted(xrefs.get(col, []))) for col in XREF_PREFIXES.values()},
    })

rows.sort(key=lambda r: r["disease_id"])
with open(OUT, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
print(f"wrote {len(rows)} diseases to {OUT}")
