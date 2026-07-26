#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rename_pdf.py
=============
Standardizes PDF filenames from "name - SN1234.pdf" to
"Name - SN1234.pdf" (Title Case), with dry-run preview, automatic
backup, and a timestamped change log.

Originally built to clean up naming inconsistencies across thousands
of pension-fund participant PDFs before an internal OneDrive migration.

Usage
-----
    python rename_pdf.py --path "/path/to/folder"                # dry run (preview only)
    python rename_pdf.py --path "/path/to/folder" --execute       # actually rename
    python rename_pdf.py --path "/path/to/folder" --execute --no-backup --no-log

Expected filename pattern: "<Name> - SN<digits>.pdf" (case-insensitive).
Files that don't match this pattern are skipped and logged, not touched.
"""

import argparse
import os
import re
import shutil
from datetime import datetime

# Name particles that should stay lowercase after Title Case
# (e.g. "bin", "van", "de" in personal names). Adjust to your locale.
LOWERCASE_PARTICLES = ["bin", "binti", "van", "de", "von", "el", "al", "den", "der"]


def to_title_case(name: str) -> str:
    """Title-case a name, then lowercase known particles again."""
    result = name.title()
    for particle in LOWERCASE_PARTICLES:
        result = re.sub(
            rf'(?<!\A)(?<!\. )\b{particle.title()}\b',
            particle,
            result,
        )
    return result


def build_new_name(filename: str) -> str | None:
    """
    Parse a filename and return its standardized version.
    Returns None if the filename doesn't match the expected pattern.
    """
    match = re.match(
        r"^(.+?)\s*(-\s*SN\d+)(\.pdf)$",
        filename,
        re.IGNORECASE,
    )
    if not match:
        return None

    name_part, sn_part, ext = match.groups()
    new_name_part = to_title_case(name_part.strip())
    sn_clean = re.sub(r"\s*-\s*", " - ", sn_part).strip()

    return f"{new_name_part} {sn_clean}{ext}"


def main():
    parser = argparse.ArgumentParser(
        description="Standardize PDF filenames to Title Case with a preview-first workflow."
    )
    parser.add_argument("--path", required=True, help="Folder containing the PDF files.")
    parser.add_argument(
        "--execute", action="store_true",
        help="Actually rename files. Without this flag, the script only previews changes (dry run).",
    )
    parser.add_argument("--no-backup", action="store_true", help="Skip creating a backup copy before renaming.")
    parser.add_argument("--no-log", action="store_true", help="Skip writing a change log file.")
    args = parser.parse_args()

    dry_run = not args.execute
    backup = not args.no_backup
    write_log = not args.no_log

    folder = os.path.abspath(args.path)
    if not os.path.isdir(folder):
        print(f"Folder not found: {folder}")
        return

    pdf_files = [f for f in os.listdir(folder) if f.lower().endswith(".pdf")]
    if not pdf_files:
        print("No PDF files found in that folder.")
        return

    if backup and not dry_run:
        backup_dir = os.path.join(folder, f"_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
        os.makedirs(backup_dir, exist_ok=True)
        for f in pdf_files:
            shutil.copy2(os.path.join(folder, f), os.path.join(backup_dir, f))
        print(f"Backup saved to: {backup_dir}\n")

    log_lines = []
    renamed = skipped = errors = 0

    print("=" * 65)
    print(f"  {'DRY RUN (preview only)' if dry_run else 'EXECUTING RENAME'}")
    print(f"  Folder : {folder}")
    print(f"  Total  : {len(pdf_files)} PDF file(s)")
    print("=" * 65)

    for filename in sorted(pdf_files):
        new_name = build_new_name(filename)

        if new_name is None:
            msg = f"[SKIP] Pattern not matched : {filename}"
            print(f"  {msg}")
            log_lines.append(msg)
            skipped += 1
            continue

        if filename == new_name:
            msg = f"[SKIP] Already correct     : {filename}"
            print(f"  {msg}")
            log_lines.append(msg)
            skipped += 1
            continue

        msg = f"[RENAME] '{filename}' -> '{new_name}'"
        print(f"  {msg}")
        log_lines.append(msg)

        if not dry_run:
            try:
                os.rename(os.path.join(folder, filename), os.path.join(folder, new_name))
                renamed += 1
            except Exception as e:
                err_msg = f"  Failed to rename: {e}"
                print(err_msg)
                log_lines.append(err_msg)
                errors += 1
        else:
            renamed += 1

    print("=" * 65)
    print(f"  {'Would rename' if dry_run else 'Renamed'} : {renamed} file(s)")
    print(f"  Skipped        : {skipped} file(s)")
    if errors:
        print(f"  Errors         : {errors} file(s)")
    print("=" * 65)

    if dry_run:
        print("\nThis was a dry run. Re-run with --execute to actually rename files.\n")

    if write_log:
        log_path = os.path.join(folder, f"rename_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(f"Date   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"Folder : {folder}\n")
            f.write(f"Mode   : {'DRY RUN' if dry_run else 'EXECUTE'}\n")
            f.write("=" * 65 + "\n")
            f.write("\n".join(log_lines))
        print(f"Log saved: {log_path}")


if __name__ == "__main__":
    main()
