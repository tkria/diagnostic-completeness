# Natural benchmark source-fidelity validation

## Scope and method

This is source-fidelity validation, not clinical re-diagnosis. The 81-case frozen primary cohort was joined to the authoritative manifest and upstream extraction by canonical/upstream case ID, never row position. Patient-specific article XML and the cited supplementary tables were inspected. Existing benchmark records were not edited. `SOURCE_UNAVAILABLE` is retained as a possible status, but no reviewed case remained unavailable: 41/44 articles were reacquired as Europe PMC XML, two author manuscripts through NCBI full text, and the remaining article through its rendered PMC/publisher text.

## Counts

- Total cases reviewed: **81**
- CONFIRMED: **62**
- AMBIGUOUS: **11**
- UNSUPPORTED: **8**
- SOURCE_UNAVAILABLE: **0**
- Requiring clinician/geneticist review: **2**
- Diagnosis discrepancies (AMBIGUOUS or UNSUPPORTED diagnosis fields): **2**
- Phenotype mapping discrepancies: **24** (15 ambiguous; 9 unsupported)
- Possible patient-misattribution cases: **1**
- Possible leakage cases: **17** (13 LEAKAGE; 4 POSSIBLE_LEAKAGE)

All **1,074** model-facing positive HPO terms are represented once in `hpo_validation.tsv`. Every case-level HPO count reconciles exactly to confirmed + ambiguous + unsupported.

## Ambiguous or unsupported cases

- `NAT81_002` — **UNSUPPORTED**: critical negation conflict for HP:0012115 Hepatitis.
- `NAT81_013` — **AMBIGUOUS**: ambiguous HPO mapping HP:0004324: weight gain is a longitudinal change, not necessarily increased current body weight.
- `NAT81_015` — **AMBIGUOUS**: ambiguous HPO mapping HP:0009830: the source says only 'neuropathy'.
- `NAT81_018` — **AMBIGUOUS**: ambiguous HPO mapping HP:0000618: legal blindness is not necessarily complete blindness.
- `NAT81_019` — **AMBIGUOUS**: ambiguous HPO mapping HP:0000331: 'small chin' does not unambiguously specify a short chin.
- `NAT81_026` — **UNSUPPORTED**: patient-misattributed HPO HP:0001250 Seizure.
- `NAT81_028` — **UNSUPPORTED**: critical negation conflict for HP:0002570 Steatorrhea.
- `NAT81_031` — **UNSUPPORTED**: critical negation conflict for HP:0012115 Hepatitis.
- `NAT81_035` — **AMBIGUOUS**: diagnosis 1 ambiguous: Main text calls the WNT10A finding pathogenic, while Supplementary Table 8 classifies it VUS (Sherloc 1.5P) and says no molecular diagnosis in the EMR.
- `NAT81_045` — **UNSUPPORTED**: critical negation conflict for HP:0000135 Hypogonadism.
- `NAT81_050` — **AMBIGUOUS**: ambiguous HPO mapping HP:0001626: evaluation for cardiovascular disease does not by itself assert this broad abnormality.
- `NAT81_055` — **AMBIGUOUS**: diagnosis 2 ambiguous: The article calls maternal chromosome 20 UPD a dual diagnosis but states that the clinical report labeled it uncertain and recommended independent confirmation.
- `NAT81_058` — **UNSUPPORTED**: critical negation conflict for HP:0001004 Lymphedema.
- `NAT81_066` — **UNSUPPORTED**: critical negation conflict for HP:0002376 Developmental regression.
- `NAT81_067` — **AMBIGUOUS**: ambiguous HPO mapping HP:0000479: 'retinal disease' is broader than abnormal retinal morphology.
- `NAT81_068` — **AMBIGUOUS**: ambiguous HPO mapping HP:0000729: the source says autism spectrum disorder was suspected, not established.
- `NAT81_071` — **UNSUPPORTED**: critical negation conflict for HP:0001363 Craniosynostosis.
- `NAT81_073` — **AMBIGUOUS**: ambiguous HPO mapping HP:0001263: cognitive delay does not by itself establish global developmental delay.
- `NAT81_078` — **AMBIGUOUS**: ambiguous HPO mapping HP:0000414: bulbous nasal tip is narrower than bulbous nose.

## Principal factual discrepancies

- Seven benchmark-positive HPO terms are explicitly negated or expressly ruled out in their patient source: hepatitis (`NAT81_002`, `NAT81_031`), steatorrhea (`NAT81_028`), hypogonadism (`NAT81_045`), lymphedema (`NAT81_058`), developmental regression (`NAT81_066`), and craniosynostosis (`NAT81_071`). These are critical discrepancies.
- Two HPO terms for `NAT81_026` (seizure and hyperkinetic movements) come from a sentence explicitly describing patient 13, while the benchmark record is patient 14. Patient 14's Table 3 row does not report either feature.
- `NAT81_035` has an unresolved within-publication conflict: the main text calls the WNT10A finding pathogenic, while Supplementary Table 8 calls it VUS and records no molecular diagnosis in the EMR.
- `NAT81_055` is described by the article as a dual diagnosis, but the chromosome-20 UPD was labeled uncertain in the clinical report and independent confirmation was recommended but not reported.

## Leakage interpretation

The frozen service payload contains case ID plus HPO IDs only; it does not directly contain genes, variants, OMIM/ORPHA IDs, truth cardinality, or free-text diagnosis fields. Nevertheless, several submitted HPO identifiers decode to exact or near-exact diagnostic labels that overlap benchmark truths (for example, Pleuropulmonary blastoma and Congenital nephrotic syndrome). They are therefore flagged as leakage or possible leakage at the semantic input level rather than being cleared merely because the wire representation is an HPO code.

## Human review

`manual_review_queue.tsv` contains narrow factual or interpretive questions only. The two diagnosis-assertion conflicts are the only cases marked as requiring clinician/geneticist review; negation, patient-number attribution, lexical mapping, and HPO-label leakage can be verified by a non-clinical curator against the cited rows/passages.
