# Case-report extraction protocol (public_multilocus_v2)

Work ONLY from local files in the repo. NEVER invent or paraphrase clinical content.
Every phenotype string must be copied VERBATIM from the source XML (typos included).

For each assigned PMCID (full text at data/public_multilocus_v2/fulltext/<PMCID>.xml):

1. Identify every individual patient in the paper who is asserted to have TWO OR MORE
   independent molecular diagnoses:
   - two (or more) distinct disease loci / mechanisms (different genes, or gene + CNV/UPD/aneuploidy);
   - each diagnosis explicitly asserted by the authors as causal — pathogenic / likely
     pathogenic / molecularly confirmed. NOT: variants of uncertain significance (VUS),
     candidate genes, susceptibility-only findings, or purely incidental secondary findings
     with no phenotype in this patient (record such cases anyway with the concern noted).
   - both conditions must be GENETIC diseases (exclude e.g. infections, acquired disease).
   - two variants in the SAME gene / same disease mechanism = NOT eligible (note it).
2. For each such patient extract:
   - patient_id_as_published (e.g. "the proband", "Patient 1", "II-1" — exact usage; if the
     paper has a single unnamed patient use "proband");
   - the COMPLETE clinical/phenotype description of that patient, verbatim, from the case
     presentation/results (join separated fragments with ' || '; give a location for each);
     include age at presentation/sex as printed. Do NOT include family members' phenotypes
     unless the family member is themselves a candidate patient.
   - each diagnosis: label verbatim, gene, variant (HGVS as printed), zygosity/inheritance,
     pathogenicity classification EXACTLY as stated and where stated;
   - eligibility_concerns list (empty if none).
3. Output one JSON per PMCID at data/public_multilocus_v2/extraction/<PMCID>.json:
{
 "pmcid": "...", "title": "...", "doi": "...", "license_as_stated": "copy the license/copyright statement",
 "verdict": "has_usable_patients" | "no_multilocus_patients" | "second_dx_not_confirmed" | "not_relevant",
 "notes": "brief screening rationale; if excluded, why",
 "patients": [ { as above } ]
}
Also HPO terms: if the paper explicitly lists HPO IDs for the patient, copy them into a
field "explicit_hpo_ids": ["HP:...", ...] inside the patient object, with location.
