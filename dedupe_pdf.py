#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dedupe_pdf.py — Detect duplicate PDFs (identical, same content, and fuzzy/similar).
Safe by default (report only). Can optionally MOVE duplicates to a "Duplicates"
folder or DELETE them, with a --dry-run flag for both.

Requirements:
- Python 3.8+
- pip install PyPDF2 rapidfuzz   (rapidfuzz is optional; only needed for --mode fuzzy)

Example usage:
  python dedupe_pdf.py --path "/folder/pdfs" --mode all --action report --output report.csv
  python dedupe_pdf.py --path "/folder/pdfs" --mode text --action move --keep newest
  python dedupe_pdf.py --path "/folder/pdfs" --mode hash --action delete --dry-run

Detection modes:
  hash  — byte-for-byte identical files (SHA-256 of file contents)
  text  — same extracted text content, even if the file bytes differ
          (e.g. re-saved or re-scanned copies of the same document)
  fuzzy — similar-but-not-identical text, using a similarity threshold
          (requires rapidfuzz; useful for near-duplicate scans)
"""

import argparse
import csv
import hashlib
import os
import re
import shutil
import sys
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

# Optional import for fuzzy matching
try:
    from rapidfuzz import fuzz
    HAVE_RAPIDFUZZ = True
except Exception:
    HAVE_RAPIDFUZZ = False

from PyPDF2 import PdfReader
from PyPDF2.errors import PdfReadError

# --------------------------
# Utilities & data model
# --------------------------

@dataclass
class FileInfo:
    path: str
    size: int
    mtime: float

@dataclass
class DuplicateItem:
    group_id: str
    group_type: str  # 'file_hash' | 'text_hash' | 'fuzzy'
    master: str
    duplicate: str
    size_bytes: int
    reason: str
    similarity: Optional[float] = None  # fuzzy mode only

SAFE_NAME_PATTERN = re.compile(r'[^\w\-. ]+', re.UNICODE)


def norm_name(name: str) -> str:
    return SAFE_NAME_PATTERN.sub('_', name)


def hash_file(path: str, algo: str = "sha256", chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def extract_text_pdf(path: str, max_pages: Optional[int] = None) -> Tuple[str, str]:
    """
    Returns (text_raw, error_msg).
    If the file is encrypted or corrupted, error_msg explains why.
    """
    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            try:
                reader.decrypt("")  # try an empty password
            except Exception:
                return "", "encrypted"
        pages = reader.pages
        text_parts = []
        page_count = len(pages)
        limit = page_count if max_pages is None else min(page_count, max_pages)
        for i in range(limit):
            try:
                txt = pages[i].extract_text() or ""
            except Exception:
                txt = ""
            text_parts.append(txt)
        return "\n".join(text_parts), ""
    except PdfReadError as e:
        return "", f"pdfread_error:{e}"
    except Exception as e:
        return "", f"error:{e.__class__.__name__}"


def normalize_text(s: str) -> str:
    """Lowercase and collapse whitespace, without stripping punctuation."""
    s = s.lower()
    s = re.sub(r'\s+', ' ', s)
    return s.strip()


def text_hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", errors="ignore")).hexdigest()


def choose_master(files: List[FileInfo], policy: str) -> FileInfo:
    """
    Choose which file in a duplicate group to keep as the "master":
      - largest / smallest: by file size
      - newest / oldest: by modified time
      - shortest_name: shortest filename
    """
    if policy == "largest":
        return max(files, key=lambda x: x.size)
    if policy == "smallest":
        return min(files, key=lambda x: x.size)
    if policy == "newest":
        return max(files, key=lambda x: x.mtime)
    if policy == "oldest":
        return min(files, key=lambda x: x.mtime)
    if policy == "shortest_name":
        return min(files, key=lambda x: len(os.path.basename(x.path)))
    return max(files, key=lambda x: x.size)


def ensure_dir(p: str):
    os.makedirs(p, exist_ok=True)


def human_size(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    f = float(n)
    while f >= 1024 and i < len(units) - 1:
        f /= 1024
        i += 1
    return f"{f:.2f} {units[i]}"


# --------------------------
# Core logic
# --------------------------

def scan_pdfs(root: str, min_size_bytes: int) -> List[FileInfo]:
    results = []
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            if not name.lower().endswith(".pdf"):
                continue
            p = os.path.join(dirpath, name)
            try:
                st = os.stat(p)
                if st.st_size < min_size_bytes:
                    continue
                results.append(FileInfo(path=p, size=st.st_size, mtime=st.st_mtime))
            except FileNotFoundError:
                continue
    return results


def detect_identical(files: List[FileInfo]) -> Dict[str, List[FileInfo]]:
    """Group files that are byte-for-byte identical (same SHA-256)."""
    by_hash: Dict[str, List[FileInfo]] = {}
    for fi in files:
        try:
            h = hash_file(fi.path, "sha256")
            by_hash.setdefault(h, []).append(fi)
        except Exception:
            continue  # unreadable file — skip
    return {k: v for k, v in by_hash.items() if len(v) >= 2}


def detect_same_text(files: List[FileInfo], max_pages_for_hash: Optional[int] = None) -> Tuple[Dict[str, List[FileInfo]], Dict[str, str]]:
    """
    Returns:
      - map of text_hash -> list of FileInfo (groups with 2+ members)
      - map of path -> status ("ok" / "no_text" / "encrypted" / error) for reporting
    """
    status: Dict[str, str] = {}
    by_thash: Dict[str, List[FileInfo]] = {}
    for fi in files:
        text, err = extract_text_pdf(fi.path, max_pages=max_pages_for_hash)
        if err:
            status[fi.path] = err
            continue
        norm = normalize_text(text)
        if len(norm) == 0:
            status[fi.path] = "no_text"
            continue
        th = text_hash(norm)
        by_thash.setdefault(th, []).append(fi)
        status[fi.path] = "ok"
    groups = {k: v for k, v in by_thash.items() if len(v) >= 2}
    return groups, status


def detect_fuzzy(files: List[FileInfo], threshold: int = 95, bucket_size: int = 500) -> List[Tuple[List[FileInfo], float]]:
    """
    Detect near-duplicates based on text similarity (requires rapidfuzz).
    Returns a list of (group_of_files, average_similarity_score).

    Strategy:
      - Extract + normalize text for every file
      - Bucket files by text length // bucket_size to reduce comparisons
      - Compare pairwise within each bucket; link files above the threshold
        into connected components (similarity groups)
    """
    if not HAVE_RAPIDFUZZ:
        return []

    texts: Dict[str, str] = {}
    buckets: Dict[int, List[FileInfo]] = {}

    for fi in files:
        txt, err = extract_text_pdf(fi.path)
        if err or not txt.strip():
            continue
        norm = normalize_text(txt)
        if not norm:
            continue
        texts[fi.path] = norm
        bucket_id = len(norm) // bucket_size
        buckets.setdefault(bucket_id, []).append(fi)

    adj: Dict[str, List[Tuple[str, float]]] = defaultdict(list)

    def compare_and_link(a: FileInfo, b: FileInfo):
        sa, sb = texts.get(a.path), texts.get(b.path)
        if not sa or not sb:
            return
        score = fuzz.token_set_ratio(sa, sb)
        if score >= threshold:
            adj[a.path].append((b.path, float(score)))
            adj[b.path].append((a.path, float(score)))

    for _, bucket_files in buckets.items():
        n = len(bucket_files)
        if n <= 1:
            continue
        for i in range(n):
            for j in range(i + 1, n):
                compare_and_link(bucket_files[i], bucket_files[j])

    # Find connected components (similarity groups)
    visited = set()
    groups: List[Tuple[List[FileInfo], float]] = []
    path_to_fi = {fi.path: fi for fi in files}

    for node in list(adj.keys()):
        if node in visited:
            continue
        comp = []
        edges_scores = []
        dq = deque([node])
        visited.add(node)
        while dq:
            cur = dq.popleft()
            comp.append(path_to_fi[cur])
            for nb, sc in adj[cur]:
                edges_scores.append(sc)
                if nb not in visited:
                    visited.add(nb)
                    dq.append(nb)
        if len(comp) >= 2:
            avg_score = sum(edges_scores) / len(edges_scores) if edges_scores else 100.0
            groups.append((comp, avg_score))

    return groups


def build_duplicate_items_from_groups(groups: Dict[str, List[FileInfo]], group_type: str, keep_policy: str) -> List[DuplicateItem]:
    items: List[DuplicateItem] = []
    for gid, fis in groups.items():
        master = choose_master(fis, keep_policy)
        for fi in fis:
            if fi.path == master.path:
                continue
            items.append(DuplicateItem(
                group_id=gid, group_type=group_type, master=master.path,
                duplicate=fi.path, size_bytes=fi.size,
                reason=f"{group_type}_match", similarity=None,
            ))
    return items


def build_duplicate_items_from_fuzzy(groups: List[Tuple[List[FileInfo], float]], keep_policy: str) -> List[DuplicateItem]:
    items: List[DuplicateItem] = []
    for idx, (fis, avg) in enumerate(groups, start=1):
        gid = f"fuzzy_{idx:06d}"
        master = choose_master(fis, keep_policy)
        for fi in fis:
            if fi.path == master.path:
                continue
            items.append(DuplicateItem(
                group_id=gid, group_type="fuzzy", master=master.path,
                duplicate=fi.path, size_bytes=fi.size,
                reason="fuzzy_match", similarity=avg,
            ))
    return items


def write_report_csv(path: str, items: List[DuplicateItem]):
    if not items:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group_id", "group_type", "master", "duplicate", "size_bytes", "size_human", "reason", "similarity"])
        for it in items:
            w.writerow([
                it.group_id, it.group_type, it.master, it.duplicate,
                it.size_bytes, human_size(it.size_bytes), it.reason,
                f"{it.similarity:.2f}" if it.similarity is not None else "",
            ])


def act_on_duplicates(items: List[DuplicateItem], action: str, dry_run: bool, base_dir: str):
    """
    action: 'report' | 'move' | 'delete'
      report — print/CSV summary only, no file changes
      move   — move duplicates into <base_dir>/Duplicates/<group_type>/
      delete — permanently delete (use --dry-run first!)
    """
    if action == "report" or not items:
        return

    dup_root = os.path.join(base_dir, "Duplicates")
    if action == "move":
        ensure_dir(dup_root)

    for it in items:
        src = it.duplicate
        if not os.path.exists(src):
            continue
        if action == "move":
            tgt_dir = os.path.join(dup_root, it.group_type, norm_name(os.path.basename(os.path.dirname(it.master)) or "_root"))
            ensure_dir(tgt_dir)
            base = os.path.basename(src)
            dst = os.path.join(tgt_dir, base)
            k = 1
            name, ext = os.path.splitext(base)
            while os.path.exists(dst):
                dst = os.path.join(tgt_dir, f"{name} ({k}){ext}")
                k += 1
            if dry_run:
                print(f"[DRY-RUN] MOVE  {src}  ->  {dst}")
            else:
                shutil.move(src, dst)
        elif action == "delete":
            if dry_run:
                print(f"[DRY-RUN] DELETE {src}")
            else:
                os.remove(src)


# --------------------------
# CLI
# --------------------------

def main():
    ap = argparse.ArgumentParser(description="Detect duplicate PDFs (identical, same content, or fuzzy/similar).")
    ap.add_argument("--path", required=True, help="Root folder containing PDF files (scanned recursively).")
    ap.add_argument("--mode", choices=["hash", "text", "fuzzy", "all"], default="all",
                     help="Detection method: hash (identical files), text (same content), fuzzy (similar), or all.")
    ap.add_argument("--threshold", type=int, default=95, help="Fuzzy similarity threshold (0-100). Default 95.")
    ap.add_argument("--min-size-kb", type=int, default=1, help="Ignore files smaller than this (KB). Default 1KB.")
    ap.add_argument("--keep", choices=["largest", "smallest", "newest", "oldest", "shortest_name"], default="largest",
                     help="Policy for choosing which file in a duplicate group to keep. Default largest.")
    ap.add_argument("--action", choices=["report", "move", "delete"], default="report",
                     help="What to do with duplicates: report only, move to a Duplicates folder, or delete.")
    ap.add_argument("--output", default="duplicate_report.csv", help="Path for the CSV report.")
    ap.add_argument("--dry-run", action="store_true", help="Simulate move/delete without making changes.")
    ap.add_argument("--max-pages", type=int, default=None, help="Limit pages scanned per file when text-hashing (for speed).")
    args = ap.parse_args()

    root = os.path.abspath(args.path)
    if not os.path.isdir(root):
        print(f"Path not found or not a directory: {root}", file=sys.stderr)
        sys.exit(2)

    print(f"Scanning: {root}")
    files = scan_pdfs(root, min_size_bytes=args.min_size_kb * 1024)
    print(f"PDFs found: {len(files)}")

    all_items: List[DuplicateItem] = []

    if args.mode in ("hash", "all"):
        print(">> Detecting identical files (file hash)...")
        h_groups = detect_identical(files)
        items = build_duplicate_items_from_groups(h_groups, "file_hash", args.keep)
        print(f"  Identical-file groups: {len(h_groups)}")
        all_items.extend(items)

    if args.mode in ("text", "all"):
        print(">> Detecting same-content files (text hash)...")
        t_groups, status = detect_same_text(files, max_pages_for_hash=args.max_pages)
        items = build_duplicate_items_from_groups(t_groups, "text_hash", args.keep)
        print(f"  Same-content groups: {len(t_groups)}")
        no_text_count = sum(1 for s in status.values() if s == "no_text")
        encrypted_count = sum(1 for s in status.values() if s == "encrypted")
        print(f"  (no extractable text: {no_text_count}, encrypted: {encrypted_count})")
        all_items.extend(items)

    if args.mode in ("fuzzy", "all"):
        if not HAVE_RAPIDFUZZ:
            print(">> Fuzzy mode requested, but 'rapidfuzz' isn't installed. Run: pip install rapidfuzz")
        else:
            print(f">> Detecting similar files (fuzzy, threshold={args.threshold})...")
            f_groups = detect_fuzzy(files, threshold=args.threshold)
            items = build_duplicate_items_from_fuzzy(f_groups, args.keep)
            print(f"  Similar-file groups: {len(f_groups)}")
            all_items.extend(items)

    if all_items:
        write_report_csv(args.output, all_items)
        print(f"Report written to: {os.path.abspath(args.output)}")
        total_space = sum(it.size_bytes for it in all_items)
        print(f"Duplicates found: {len(all_items)} file(s) (potential savings: {human_size(total_space)})")
    else:
        print("No duplicates found for the selected mode(s).")

    if args.action in ("move", "delete") and all_items:
        print(f"Running action: {args.action}  (dry-run={args.dry_run})")
        act_on_duplicates(all_items, args.action, args.dry_run, base_dir=root)
        print("Dry run complete. No changes made." if args.dry_run else "Action complete.")


if __name__ == "__main__":
    main()
