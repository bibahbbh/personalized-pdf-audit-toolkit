#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_pdf_completeness.py
==========================
Cross-checks whether a PDF exists for every record in a master Excel list,
matching purely by a unique Serial Number (SN) — not by name.

Why match by SN instead of name?
  - Names in scanned filenames often differ slightly from the Excel master
    (spelling, spacing, titles like "Dr.") — SN is the reliable identifier.

Extra feature — duplicate SN detection:
  If multiple PDFs share the same SN, all of them are reported so you can
  investigate which one is correct (e.g. re-scans, misfiled documents).

Excel format   : two columns — Name | Serial Number
PDF name format: any of these variants are handled —
  "Name - SN1234.pdf"
  "Name - SN 1234.pdf"
  "Name - SN01234.pdf"
  "Dr. Na.me - SN 01234.pdf"   (periods in the name are fine; SN is still parsed)

Output columns added to the audit report:
  Normalized SN   — the SN as parsed from Excel (leading zeros stripped)
  Matched PDF(s)  — actual filename(s) found on disk for that SN
  PDF Count       — how many PDFs matched (1 = OK, 0 = missing, 2+ = duplicate)
  Status          — FOUND / MISSING / DUPLICATE SN

Usage
-----
    python check_pdf_completeness.py --excel data.xlsx --pdf-folder ./pdfs --output audit_result.xlsx

    # If your columns aren't in positions 0 and 1, name them explicitly:
    python check_pdf_completeness.py --excel data.xlsx --pdf-folder ./pdfs \\
        --name-col "Participant Name" --sn-col "Serial Number"
"""

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd

# Matches "- SN<optional space><digits>" near the end of a filename stem.
# Uses search(), not match(), so periods or titles earlier in the name are fine.
#   "Name - SN1234"          -> matches
#   "Dr. Name - SN 01234"    -> matches
#   "A.B. Some One - SN 99"  -> matches
_PDF_SN_PATTERN = re.compile(r"-\s*SN\s*(?P<sn>\d+)\s*$", re.IGNORECASE)


def normalize_sn(raw) -> str:
    """
    Normalize a serial number to a plain integer string.
    Handles floats (1234.0 -> "1234"), leading zeros, and whitespace.
    """
    s = str(raw).strip()
    if s.endswith(".0"):
        s = s[:-2]
    try:
        return str(int(s))
    except ValueError:
        return s.lower()  # non-numeric: keep as-is, lowercased


def build_sn_to_pdfs(pdf_folder: str) -> dict:
    """
    Scan the PDF folder and build a dict of:
        normalized_sn -> [list of filenames containing that SN]

    A list (not a single value) is used so ALL files sharing an SN are
    captured — duplicate SNs will have len(list) > 1.
    """
    folder = Path(pdf_folder)
    if not folder.exists():
        raise FileNotFoundError(f"PDF folder not found: {pdf_folder}")

    sn_map = defaultdict(list)
    skipped = []

    for f in sorted(folder.iterdir()):
        if f.suffix.lower() != ".pdf":
            continue
        m = _PDF_SN_PATTERN.search(f.stem)
        if not m:
            skipped.append(f.name)
            continue
        sn = normalize_sn(m.group("sn"))
        sn_map[sn].append(f.name)

    if skipped:
        print(f"\n[!] {len(skipped)} PDF(s) skipped (no SN pattern found):")
        for name in skipped:
            print(f"    - {name}")

    return dict(sn_map)


def run_audit(excel_path: str, pdf_folder: str, name_col, sn_col, output_path: str):
    print(f"Loading Excel: {excel_path}")
    df = pd.read_excel(excel_path, header=0)

    name_series = df.iloc[:, name_col] if isinstance(name_col, int) else df[name_col]
    sn_series = df.iloc[:, sn_col] if isinstance(sn_col, int) else df[sn_col]

    print(f"\nScanning PDF folder: {pdf_folder}")
    sn_to_pdfs = build_sn_to_pdfs(pdf_folder)
    total_pdfs = sum(len(v) for v in sn_to_pdfs.values())
    print(f"   Found {total_pdfs} PDF(s) across {len(sn_to_pdfs)} unique SN(s).")

    disk_dupes = {sn: files for sn, files in sn_to_pdfs.items() if len(files) > 1}
    if disk_dupes:
        print(f"\n[!] {len(disk_dupes)} SN(s) on disk already have multiple PDFs:")
        for sn, files in disk_dupes.items():
            print(f"    SN {sn}:")
            for f in files:
                print(f"       -> {f}")

    print()

    norm_sns, matched_files, pdf_counts, statuses = [], [], [], []

    for _, serial in zip(name_series, sn_series):
        sn = normalize_sn(serial)
        matches = sn_to_pdfs.get(sn, [])
        count = len(matches)

        norm_sns.append(sn)
        matched_files.append("  |  ".join(matches) if matches else "-")
        pdf_counts.append(count)

        if count == 0:
            statuses.append("MISSING")
        elif count == 1:
            statuses.append("FOUND")
        else:
            statuses.append("DUPLICATE SN")

    audit_df = df.copy()
    audit_df["Normalized SN"] = norm_sns
    audit_df["Matched PDF(s)"] = matched_files
    audit_df["PDF Count"] = pdf_counts
    audit_df["Status"] = statuses

    total = len(audit_df)
    found = statuses.count("FOUND")
    missing = statuses.count("MISSING")
    duplicate = statuses.count("DUPLICATE SN")

    print("Audit Summary")
    print(f"   Total records : {total}")
    print(f"   Found         : {found}")
    print(f"   Missing       : {missing}")
    print(f"   Duplicate SN  : {duplicate}")

    audit_df.to_excel(output_path, index=False)
    print(f"\nAudit report saved to: {output_path}")

    if missing > 0:
        print(f"\nMISSING PDFs ({missing}):")
        for _, row in audit_df[audit_df["Status"] == "MISSING"].iterrows():
            name_val = row.iloc[name_col] if isinstance(name_col, int) else row[name_col]
            print(f"   SN {str(row['Normalized SN']):>10}  |  Excel name: {name_val}")

    if duplicate > 0:
        print(f"\nDUPLICATE SN — multiple PDFs share the same SN ({duplicate} Excel row(s) affected):")
        for _, row in audit_df[audit_df["Status"] == "DUPLICATE SN"].iterrows():
            name_val = row.iloc[name_col] if isinstance(name_col, int) else row[name_col]
            print(f"   SN {str(row['Normalized SN']):>10}  |  Excel name: {name_val}")
            for pdf in row["Matched PDF(s)"].split("  |  "):
                print(f"               -> {pdf}")


def _col_arg(value: str):
    """Allow --name-col / --sn-col to be either an integer index or a column header name."""
    try:
        return int(value)
    except ValueError:
        return value


def main():
    parser = argparse.ArgumentParser(
        description="Cross-check a master Excel list against a folder of PDFs, matching by serial number."
    )
    parser.add_argument("--excel", required=True, help="Path to the Excel file with Name/Serial Number columns.")
    parser.add_argument("--pdf-folder", required=True, help="Folder containing the PDF files to check.")
    parser.add_argument("--name-col", type=_col_arg, default=0, help="Name column: index (default 0) or header text.")
    parser.add_argument("--sn-col", type=_col_arg, default=1, help="Serial number column: index (default 1) or header text.")
    parser.add_argument("--output", default="audit_result.xlsx", help="Path to save the audit report (default: audit_result.xlsx).")
    args = parser.parse_args()

    try:
        run_audit(args.excel, args.pdf_folder, args.name_col, args.sn_col, args.output)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
