# PDF Document Automation Toolkit

Three small Python CLI tools built to clean up and audit a large folder of
scanned PDF documents during a records-management / document-liquidation
project. Originally built with AI assistance, then reviewed, tested, and
modified by hand before use against real data.

All three are safe by default: each supports a dry-run / report-only mode
so nothing is changed on disk until you explicitly confirm.

| Script | What it does |
|---|---|
| [`rename_pdf.py`](./rename_pdf.py) | Standardizes inconsistent PDF filenames to Title Case |
| [`dedupe_pdf.py`](./dedupe_pdf.py) | Detects duplicate PDFs by file hash, text content, or fuzzy similarity |
| [`check_pdf_completeness.py`](./check_pdf_completeness.py) | Cross-checks a master Excel list against a PDF folder to find missing or duplicate records |

## Requirements

```bash
pip install pandas PyPDF2 openpyxl
pip install rapidfuzz   # optional, only needed for dedupe_pdf.py --mode fuzzy
```

---

## `rename_pdf.py`

Standardizes filenames like `"john doe - SN1234.pdf"` into
`"John Doe - SN1234.pdf"`, with a backup and a change log.

```bash
# Preview changes only (default — nothing is renamed)
python rename_pdf.py --path "/path/to/folder"

# Actually rename, with automatic backup + log
python rename_pdf.py --path "/path/to/folder" --execute

# Skip the backup or log if you don't need them
python rename_pdf.py --path "/path/to/folder" --execute --no-backup --no-log
```

Expected filename pattern: `<Name> - SN<digits>.pdf` (case-insensitive).
Files that don't match are skipped, not touched. Name particles like
`bin`, `van`, `de` are kept lowercase after Title Case — edit the
`LOWERCASE_PARTICLES` list at the top of the script for your own use case.

---

## `dedupe_pdf.py`

Finds duplicate PDFs three ways:

- **`hash`** — byte-for-byte identical files
- **`text`** — same extracted text, even if the file bytes differ (e.g. a
  re-saved or re-scanned copy)
- **`fuzzy`** — similar-but-not-identical text, above a similarity threshold
  (requires `rapidfuzz`)

```bash
# Report all duplicate types to a CSV, no files touched
python dedupe_pdf.py --path "/path/to/folder" --mode all --output report.csv

# Move exact duplicates into a Duplicates/ subfolder, keeping the newest copy
python dedupe_pdf.py --path "/path/to/folder" --mode hash --action move --keep newest

# Preview a delete before actually running it
python dedupe_pdf.py --path "/path/to/folder" --mode hash --action delete --dry-run
```

`--action` defaults to `report` (no changes). `move` and `delete` both
support `--dry-run` to preview what would happen first.

---

## `check_pdf_completeness.py`

Cross-references a master Excel list (Name + Serial Number columns)
against a folder of scanned PDFs, matching by serial number rather than
name — since names in scanned filenames often don't match the master
list exactly (spelling, spacing, titles), while a serial number is a
reliable unique key.

```bash
python check_pdf_completeness.py --excel data.xlsx --pdf-folder ./pdfs --output audit_result.xlsx

# If your columns aren't the first two, name them explicitly:
python check_pdf_completeness.py --excel data.xlsx --pdf-folder ./pdfs \
    --name-col "Participant Name" --sn-col "Serial Number"
```

Output is an Excel report with each record marked `FOUND`, `MISSING`, or
`DUPLICATE SN` (when more than one PDF matches the same serial number —
useful for catching misfiled or re-scanned documents).

Expected PDF filename pattern: anything ending in `- SN<digits>.pdf`,
e.g. `"Name - SN1234.pdf"` or `"Dr. Na.me - SN 01234.pdf"`.

---

## Notes

- These scripts were originally written against real participant records;
  the versions here have been genericized — hardcoded paths replaced with
  CLI arguments, and any organization-specific details removed.
- No sample data, real filenames, or output reports are included in this
  repo, since the original use case involved personally identifiable
  information.
