#!/usr/bin/env python3
"""Fetch full-text XML (and supplementary file archives for cohort papers)
for pursued public multilocus candidate sources.

Full text comes from Europe PMC, falling back to NCBI PMC E-utilities
(efetch, db=pmc) when Europe PMC has none.

Writes data/public_multilocus_v2/fulltext/<PMCID>.xml
       data/public_multilocus_v2/supplements/<PMCID>_suppl.zip
       data/public_multilocus_v2/fetch_log.csv
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import pathlib
import time
import urllib.error
import urllib.request

OUT = pathlib.Path("data/public_multilocus_v2")
FT = OUT / "fulltext"
SUP = OUT / "supplements"

# (pmcid, short_label, role)  role: cohort -> also fetch supplements
PURSUE = [
    # --- cohort / case-series candidates with potential per-patient tables ---
    ("PMC12234204", "UDN_prevalence_2025", "cohort"),
    ("PMC5335876", "Posey_2017_NEJM", "cohort"),
    ("PMC8546040", "Mitani_2021_AJHG_Turkish", "cohort"),
    ("PMC6450542", "Karaca_2018_GIM", "cohort"),
    ("PMC8633282", "Multilocus_systematic_phenotyping_2021", "cohort"),
    ("PMC8962553", "Skeletal_dual_2022", "cohort"),
    ("PMC8773038", "HearingLoss_dual_2021", "cohort"),
    ("PMC11020671", "Sibling_pairs_NDD_2024", "cohort"),
    ("PMC11390182", "NorthIndia_ID_blended_2024", "cohort"),
    ("PMC12954329", "CongenitalAnomalies_tumors_dual_2026", "cohort"),
    ("PMC13399297", "Brazil_NF1_WGS_2026", "cohort"),
    ("PMC6857777", "IRD_nonocular_2019", "cohort"),
    ("PMC9609164", "MdnCNV_2022", "cohort"),
    ("PMC6774997", "Smith_Ambry_multiplefindings_2019", "cohort"),
    ("PMC11919036", "Pediatric_GS_multidx_2024", "cohort"),
    ("PMC11015677", "Dual_five_pediatric_2024", "cohort"),
    ("PMC4892996", "Posey_2016_adultWES", "cohort"),
    ("PMC4326249", "Yang_2014_JAMA", "cohort"),
    ("PMC7710562", "Axonopathies_nonMendelian_2020", "cohort"),
    ("PMC8445517", "CNV_SNV_AR_2020", "cohort"),
    ("PMC9547837", "Immune_1000families_2022", "cohort"),
    ("PMC6916397", "Qatar_509families_2019", "cohort"),
    ("PMC6525387", "Microarray_11020_2019", "cohort"),
    ("PMC12322215", "FSHD_comorbid_2025", "cohort"),
    ("PMC11754811", "Exome_18994_2025", "cohort"),
    ("PMC7536406", "Pakistani_349families_2020", "cohort"),
    ("PMC5361813", "Eldomery_2017_unsolved", "cohort"),
    ("PMC4731160", "Bayram_2016_arthrogryposis", "cohort"),
    ("PMC11502271", "TANGO2_22q11_2024", "cohort"),
    ("PMC5502059", "Monies_2017_Saudi", "cohort"),
    ("PMC6481166", "Splinter_2018_UDN_NEJM", "cohort"),
    ("PMC6289717", "Turner_dual_2018", "cohort"),
    ("PMC13023965", "NDD_exome_litbased_2026", "cohort"),
    ("PMC9514873", "Brazil_500_2022", "cohort"),
    ("PMC12110948", "Brazil_genodermatoses_2025", "cohort"),
    ("PMC11889135", "Iran_IRD_2025", "cohort"),
    ("PMC10978702", "DeepPhenotyping_172_2024", "cohort"),
    ("PMC7549585", "UDN_missed_diagnoses_2020", "cohort"),
    # --- case reports / small series (open access) ---
    ("PMC13402516", "Ecuador_CHD_dual_2026", "case"),
    ("PMC12995185", "DMD_GJA1_FYCO1_2026", "case"),
    ("PMC12840337", "PWS_TMC1_2026", "case"),
    ("PMC13020123", "CEP290_GLI3_2026", "case"),
    ("PMC13134829", "Leriche_dual_2026", "case"),
    ("PMC12885802", "MCM4_RYR1_G6PD_2026", "case"),
    ("PMC13059480", "NF1_PeutzJeghers_2026", "case"),
    ("PMC13070642", "COL4A6_dual_2026", "case"),
    ("PMC12531231", "STAT1_STAT3_2025", "case"),
    ("PMC12432288", "HSP_dual_2025", "case"),
    ("PMC11847699", "IVD_dual_2025", "case"),
    ("PMC12813934", "WAS_Ghoshal_2025", "case"),
    ("PMC12716291", "Lafora_TRIO_SHANK3_2025", "case"),
    ("PMC11384340", "NOTCH3_RNF213_2024", "case"),
    ("PMC12094353", "SERPINA11_hydrops_2024", "case"),
    ("PMC11484756", "UQCRFS1_GJA8_2024", "case"),
    ("PMC11378366", "Achondroplasia_MFDM_2024", "case"),
    ("PMC11296045", "BCAP31_GA3_2024", "case"),
    ("PMC11679737", "ERCC4_OTOA_2024", "case"),
    ("PMC10373501", "Artemis_3M_2023", "case"),
    ("PMC10448386", "BWS_PHP1B_2023", "case"),
    ("PMC9747140", "PWS_SPG11_2022", "case"),
    ("PMC9778442", "Dual_recessive_consang_2022", "case"),
    ("PMC8680898", "Zellweger_CMD_2021", "case"),
    ("PMC7862086", "SRS_SPG50_2021", "case"),
    ("PMC7963420", "LZTR1_7q11dup_2021", "case"),
    ("PMC8751416", "RIT1_PIK3CA_2021", "case"),
    ("PMC7577549", "Alexander_SCA6_2020", "case"),
    ("PMC7398275", "TRPS1_OCNS_2020", "case"),
    ("PMC7033498", "HSP_ID_family_2020", "case"),
    ("PMC7765239", "CMT_multilocus_2020", "case"),
    ("PMC6327496", "SHOX_15q25_2019", "case"),
    ("PMC5771904", "PDGFRB_CASR_2018", "case"),
    ("PMC12940567", "LangerGiedion_CdLS4_HMO_2026", "case"),
    ("PMC12951314", "DDOD_hypoKPP_2025", "case"),
    ("PMC12405443", "CXCR4_NFKB1_2025", "case"),
    ("PMC12739649", "ASXL3_15q11del_2025", "case"),
    ("PMC12609313", "CTX_Klinefelter_BRCA2_2025", "case"),
    ("PMC11610623", "ERCC8_NDUFAF2_UPD5_2024", "case"),
    ("PMC8123746", "rMED_Stargardt_2021", "case"),
    ("PMC8599285", "CGD_WBS_2021", "case"),
    ("PMC6330566", "WSShah_SCD_2019", "case"),
    ("PMC6332862", "ANKRD11_GEFS_2019", "case"),
    ("PMC5956920", "FGG_TBCD_2018", "case"),
    ("PMC6028413", "GLI2_UPD20_2018", "case"),
    ("PMC8776155", "ACTG1_dual_2022", "case"),
    ("PMC9141324", "HaoFountain_cooccur_2022", "case"),
    ("PMC8303239", "CNOT3_SMAD6_2021", "case"),
    ("PMC10900262", "DAB1_C9ORF72_2022", "case"),
    ("PMC12571453", "LDLR_ABCG8_2025", "case"),
    ("PMC11905553", "XY_DSD_aceruloplasminemia_2025", "case"),
    ("PMC10418305", "OBAIRH_DMD_2023", "case"),
    ("PMC10666861", "DM1_Parkinson_2023", "case"),
    ("PMC10803213", "TSC_KBG_inversion_2024", "case"),
    ("PMC8751417", "Triple_COL2A1_mosaic_2021", "case"),
    ("PMC11797297", "Triple_CDPX_MECP2_2025", "case"),
    ("PMC10778870", "Triple_leukodystrophy_2023", "case"),
    ("PMC12001422", "Prenatal_VdEG_double_2025", "case"),
    ("PMC13000858", "Three_pediatric_dual_2026", "case"),
    ("PMC10445432", "Cockayne_MEN1_2021", "case"),
    ("PMC6486584", "CASK_NF1_siblings_2019", "case"),
    ("PMC6953252", "CTNNB1_TBX4_2019", "case"),
    ("PMC13025527", "Rett_cooccur_2026", "case"),
    ("PMC8072659", "Microcephaly_dual_2021", "case"),
    ("PMC11068520", "Hypopituitarism_OI_2024", "case"),
    ("PMC12136569", "DSD_CoQ10_2025", "case"),
    ("PMC11822794", "TECPR2_Temple_2025", "case"),
    ("PMC12707963", "NicolaidesBaraitser_craniosynostosis_2025", "case"),
    ("PMC12324731", "Skeletal_cardiac_3genes_2025", "case"),
    ("PMC12707938", "MECP2_EPHB4_2025", "case"),
    ("PMC11149981", "CH6_SnijdersBlok_2024", "case"),
    ("PMC10941903", "MLD_GA1_2024", "case"),
    ("PMC9319862", "Atypical_composite_double_2022", "case"),
    ("PMC9149400", "PelgerHuet_osteochondroma_deafness_2022", "case"),
    ("PMC8837671", "Egypt_multilocus_infant_2022", "case"),
    ("PMC6661004", "Leigh_two_genes_2019", "case"),
    ("PMC5803684", "EllisVanCreveld_HL_2017", "case"),
    ("PMC5561000", "PWS_twins_dual_2017", "case"),
    ("PMC4989199", "Three_singlegene_blended_2016", "case"),
    ("PMC4667131", "PMP22_RAI1_2015", "case"),
]


def sha256(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


RETRIES = 4


def dl(url: str, dest: pathlib.Path) -> tuple[str, int]:
    req = urllib.request.Request(url, headers={"User-Agent": "multilocus-benchmark-curation/1.0"})
    # Europe PMC rate-limits and times out on large supplement archives;
    # retry with backoff before recording a failure.  A 404 is final.
    for attempt in range(RETRIES):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                data = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404 or attempt == RETRIES - 1:
                return f"error:{type(e).__name__}", 0
        except Exception as e:  # noqa: BLE001
            if attempt == RETRIES - 1:
                return f"error:{type(e).__name__}", 0
        time.sleep(5 * 2 ** attempt)
    if not data or (dest.suffix == ".xml" and b"<" not in data[:200]):
        return "empty_or_not_xml", 0
    dest.write_bytes(data)
    return "ok", len(data)


def pursued() -> list[tuple[str, str, str]]:
    """PURSUE plus any extracted source it does not list.

    Two of the 87 extracted sources (found by reference chasing and the
    parallel Codex screen) were fetched outside this list during curation.
    source_selection.csv records every extracted source, so regeneration
    fetches those too, as case reports (full text only)."""
    listed = {pmcid for pmcid, _, _ in PURSUE}
    extra = []
    selection = OUT / "source_selection.csv"
    if selection.exists():
        for row in csv.DictReader(selection.open(encoding="utf-8")):
            if row["pmcid"] not in listed:
                extra.append((row["pmcid"], row["label"] or "extracted_outside_fetch_list", "case"))
    return PURSUE + extra


def main() -> None:
    FT.mkdir(parents=True, exist_ok=True)
    SUP.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    log_path = OUT / "fetch_log.csv"
    rows = []
    for pmcid, label, role in pursued():
        xml_dest = FT / f"{pmcid}.xml"
        if xml_dest.exists():
            status, nbytes = "cached", xml_dest.stat().st_size
        else:
            url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
            status, nbytes = dl(url, xml_dest)
            time.sleep(0.5)
            if status != "ok":
                # Europe PMC serves no full text for some author manuscripts
                # and publisher-restricted articles; NCBI PMC does, and that is
                # where the curation's copies of those 12 sources came from.
                ncbi = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
                        f"?db=pmc&id={pmcid.removeprefix('PMC')}&retmode=xml")
                fallback, nbytes = dl(ncbi, xml_dest)
                status = f"{status};ncbi_efetch:{fallback}"
                time.sleep(0.5)
        rows.append({"pmcid": pmcid, "label": label, "role": role, "kind": "fulltext",
                     "status": status, "bytes": nbytes,
                     "sha256": sha256(xml_dest) if xml_dest.exists() else "",
                     "retrieved_utc": now})
        print(f"{pmcid} {label} fulltext: {status} ({nbytes}b)", flush=True)
        if role == "cohort":
            sup_dest = SUP / f"{pmcid}_suppl.zip"
            if sup_dest.exists():
                s2, n2 = "cached", sup_dest.stat().st_size
            else:
                url2 = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/supplementaryFiles"
                s2, n2 = dl(url2, sup_dest)
                time.sleep(0.5)
            rows.append({"pmcid": pmcid, "label": label, "role": role, "kind": "supplement_zip",
                         "status": s2, "bytes": n2,
                         "sha256": sha256(sup_dest) if sup_dest.exists() else "",
                         "retrieved_utc": now})
            print(f"  supplements: {s2} ({n2}b)", flush=True)

    with log_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"log -> {log_path}")


if __name__ == "__main__":
    main()
