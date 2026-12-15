"""Rewrite a filled v1.0 / v1.0.1 / v1.0.2 full template for v2.0.0 (#159).

Run from the repository root (pip install pyyaml openpyxl):

    python doc_gen_scripts/migrate_v1_to_v2.py filled.xlsx -o filled_v2.xlsx

A folder of CSV files, one per sheet, works in place of the workbook.
projectMetadata.csv needs columns term_name and project_level. Every other
CSV has term names in the first row.

Renames and merges are read from each slot's aliases. Two things are not
aliases, so they are listed here and are the parts to edit as the model changes:

- SIZE_SWAP: v1.0 size_frac_low was the pre-filter. Rename that column to
  size_frac_up first, then rename size_frac to size_frac_low. The other order
  overwrites one column with the other.
- MOVES: pcr_rep and pcr2_plate_id leave projectMetadata. assay_name leaves
  sampleMetadata. A single project value is copied down the destination column.
  Differing assay_name values stay on sampleMetadata and are listed in the report.

The report is written next to the output as <name>.changes.txt. A value is
never cleared unless that report says where it went.
"""
import argparse
import csv
import os

import yaml
from openpyxl import Workbook, load_workbook

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLOTS = os.path.join(ROOT, "slots")
SKIP_SHEETS = {"README", "Drop-down values"}

# (old name, new name), in this order. See the module docstring.
SIZE_SWAP = (("size_frac_low", "size_frac_up"), ("size_frac", "size_frac_low"))

# (term, source sheet, destination sheet). assay_name is handled separately.
MOVES = (
    ("pcr_rep", "projectMetadata", "sampleMetadata"),
    ("pcr2_plate_id", "projectMetadata", "experimentRunMetadata"),
)


def text(value):
    if value is None:
        return ""
    return str(value).strip()


def filled(value):
    return value if text(value) else None


def load_rules():
    """alias -> new name, and new name -> [old names] for slots with several aliases."""
    renames = {}
    merges = {}
    for file_name in sorted(os.listdir(SLOTS)):
        if not file_name.endswith(".yaml"):
            continue
        with open(os.path.join(SLOTS, file_name), encoding="utf-8") as handle:
            slot = yaml.safe_load(handle) or {}
        name = slot.get("name")
        aliases = slot.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        if not name or not aliases:
            continue
        if len(aliases) == 1:
            renames[aliases[0]] = name
        else:
            merges[name] = list(aliases)
    return renames, merges


def is_project(ws):
    return text(ws.cell(1, 3).value) == "term_name" and text(ws.cell(1, 4).value) == "project_level"


def is_data(ws):
    return text(ws.cell(1, 1).value).startswith("#")


def name_cells(ws):
    if is_project(ws):
        for row in range(2, ws.max_row + 1):
            yield ws.cell(row, 3)
    elif is_data(ws):
        for col in range(1, ws.max_column + 1):
            yield ws.cell(3, col)


def names_present(ws):
    return {text(cell.value) for cell in name_cells(ws)} - {""}


def rename_term(ws, old, new, report):
    cells = [cell for cell in name_cells(ws) if text(cell.value) == old]
    if not cells:
        return
    if new in names_present(ws):
        report.append(f"{ws.title}: left {old} in place; {new} is already on this sheet")
        return
    for cell in cells:
        cell.value = new
        report.append(f"{ws.title}: renamed {old} to {new}")


def project_row(ws, term):
    for row in range(2, ws.max_row + 1):
        if text(ws.cell(row, 3).value) == term:
            return row
    return None


def header_columns(ws):
    columns = {}
    for col in range(1, ws.max_column + 1):
        name = text(ws.cell(3, col).value)
        if name and name not in columns:
            columns[name] = col
    return columns


def combine(values):
    """Original values, in order, without empties or exact repeats."""
    kept = []
    for value in values:
        if filled(value) is None:
            continue
        if all(text(value) != text(existing) for existing in kept):
            kept.append(value)
    if not kept:
        return None
    if len(kept) == 1:
        return kept[0]
    return " | ".join(text(value) for value in kept)


def merge_project(ws, new, olds, report):
    rows = {}
    for name in [new, *olds]:
        row = project_row(ws, name)
        if row is not None:
            rows[name] = row
    sources = [name for name in olds if name in rows]
    if not sources:
        return
    values = [ws.cell(rows[name], 4).value for name in sources]
    merged = combine(values)
    keep = sources[0]
    ws.cell(rows[keep], 3).value = new
    ws.cell(rows[keep], 4).value = merged
    report.append(f"{ws.title}: {keep} is now {new}")
    for name, value in zip(sources, values):
        if filled(value) is not None:
            report.append(f"{ws.title}: {name} {text(value)!r} -> {new}")
    if merged is not None and " | " in text(merged):
        report.append(f"{ws.title}: {new} joined different values with ' | '")
    for name in sources[1:]:
        if filled(ws.cell(rows[name], 4).value) is not None:
            report.append(f"{ws.title}: cleared {name} after merging into {new}")
        ws.cell(rows[name], 4).value = None


def merge_data(ws, new, olds, report):
    columns = header_columns(ws)
    sources = [name for name in olds if name in columns]
    if not sources:
        return
    keep_name = new if new in columns else sources[0]
    keep = columns[keep_name]
    others = [columns[name] for name in sources if columns[name] != keep]
    ws.cell(3, keep).value = new
    joined = []
    for row in range(4, ws.max_row + 1):
        values = [ws.cell(row, col).value for col in [keep, *others]]
        merged = combine(values)
        if merged is not None and " | " in text(merged):
            joined.append(row)
        if any(filled(value) is not None for value in values):
            ws.cell(row, keep).value = merged
        for col in others:
            ws.cell(row, col).value = None
    report.append(f"{ws.title}: {keep_name} is now {new}")
    for name in sources:
        if columns[name] != keep:
            report.append(f"{ws.title}: merged column {name} into {new}")
    if joined:
        report.append(f"{ws.title}: {new} joined different values on rows {joined}")
    for col in others:
        for row in (1, 2, 3):
            ws.cell(row, col).value = None


def last_header_column(ws):
    last = 1
    for col in range(1, ws.max_column + 1):
        if text(ws.cell(3, col).value):
            last = col
    return last


def ensure_sheet(wb, title):
    if title in wb.sheetnames:
        return wb[title]
    ws = wb.create_sheet(title)
    ws.cell(1, 1).value = "# requirement_level_code"
    ws.cell(2, 1).value = "# section"
    ws.cell(3, 1).value = "samp_name"
    return ws


def data_row_numbers(ws):
    rows = [row for row in range(4, ws.max_row + 1) if text(ws.cell(row, 1).value)]
    return rows or [4]


def move_project_value(wb, term, source, dest, report):
    if source not in wb.sheetnames:
        return
    src = wb[source]
    if not is_project(src):
        return
    row = project_row(src, term)
    if row is None:
        return
    value = src.cell(row, 4).value
    if filled(value) is None:
        report.append(f"{source}: {term} is empty; not copied")
        return
    ws = ensure_sheet(wb, dest)
    columns = header_columns(ws)
    if term in columns:
        col = columns[term]
    else:
        col = last_header_column(ws) + 1
        ws.cell(3, col).value = term
    copied = 0
    for data_row in data_row_numbers(ws):
        current = ws.cell(data_row, col).value
        if filled(current) is None:
            ws.cell(data_row, col).value = value
            copied += 1
        elif text(current) != text(value):
            report.append(
                f"{dest} row {data_row}: kept {term} {text(current)!r}; "
                f"did not overwrite with {text(value)!r}"
            )
    if copied == 0:
        report.append(f"{source}: left {term} {text(value)!r} in place; destination rows already differ")
        return
    src.cell(row, 4).value = None
    report.append(f"moved {term} from {source} to {dest} ({copied} row(s)); project cell cleared")


def move_assay_name(wb, report):
    if "sampleMetadata" not in wb.sheetnames:
        return
    ws = wb["sampleMetadata"]
    if not is_data(ws):
        return
    columns = header_columns(ws)
    if "assay_name" not in columns:
        return
    col = columns["assay_name"]
    found = []
    for row in range(4, ws.max_row + 1):
        value = ws.cell(row, col).value
        if filled(value) is not None:
            found.append((row, value))
    unique = []
    for _, value in found:
        if all(text(value) != text(existing) for existing in unique):
            unique.append(value)
    if len(unique) > 1:
        report.append(
            "sampleMetadata: left assay_name in place. Rows disagree, and v2.0.0 "
            "has no assay_name column on this sheet."
        )
        for row, value in found:
            report.append(f"  row {row}: {text(value)!r}")
        return
    if len(unique) == 1:
        if "projectMetadata" not in wb.sheetnames or not is_project(wb["projectMetadata"]):
            report.append(
                f"sampleMetadata: left assay_name {text(unique[0])!r} in place; "
                "no projectMetadata sheet to receive it"
            )
            return
        project = wb["projectMetadata"]
        row = project_row(project, "assay_name")
        current = project.cell(row, 4).value if row else None
        if filled(current) is not None and text(current) != text(unique[0]):
            report.append(
                f"projectMetadata assay_name is already {text(current)!r}; "
                f"left sampleMetadata assay_name ({text(unique[0])!r}) in place"
            )
            return
        if row is None:
            row = project.max_row + 1
            project.cell(row, 3).value = "assay_name"
        project.cell(row, 4).value = unique[0]
    for row in range(1, max(ws.max_row, 3) + 1):
        ws.cell(row, col).value = None
    if unique:
        report.append(
            f"sampleMetadata: assay_name {text(unique[0])!r} moved to projectMetadata; column cleared"
        )
    else:
        report.append("sampleMetadata: removed empty assay_name column header")


def convert(wb, report):
    renames, merges = load_rules()
    sheets = [ws for ws in wb.worksheets if ws.title not in SKIP_SHEETS]
    for old, new in SIZE_SWAP:
        for ws in sheets:
            rename_term(ws, old, new, report)
    for old, new in renames.items():
        for ws in sheets:
            rename_term(ws, old, new, report)
    for new, olds in merges.items():
        for ws in sheets:
            if is_project(ws):
                merge_project(ws, new, olds, report)
            elif is_data(ws):
                merge_data(ws, new, olds, report)
    for term, source, dest in MOVES:
        move_project_value(wb, term, source, dest, report)
    move_assay_name(wb, report)
    if not report:
        report.append("No changes.")


def workbook_from_csv_dir(folder):
    paths = [os.path.join(folder, name) for name in sorted(os.listdir(folder)) if name.lower().endswith(".csv")]
    if not paths:
        raise SystemExit(f"No CSV files in {folder}")
    wb = Workbook()
    wb.remove(wb.active)
    for path in paths:
        title = os.path.splitext(os.path.basename(path))[0]
        with open(path, newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.reader(handle))
        ws = wb.create_sheet(title)
        if not rows:
            continue
        header = [cell.strip() for cell in rows[0]]
        if "term_name" in header and "project_level" in header:
            name_at = header.index("term_name")
            value_at = header.index("project_level")
            ws.cell(1, 3).value = "term_name"
            ws.cell(1, 4).value = "project_level"
            for out_row, record in enumerate(rows[1:], start=2):
                ws.cell(out_row, 3).value = record[name_at] if name_at < len(record) else None
                ws.cell(out_row, 4).value = record[value_at] if value_at < len(record) else None
            continue
        if header and header[0].startswith("#"):
            for r, record in enumerate(rows, start=1):
                for c, value in enumerate(record, start=1):
                    ws.cell(r, c).value = value or None
            continue
        ws.cell(1, 1).value = "# requirement_level_code"
        ws.cell(2, 1).value = "# section"
        for r, record in enumerate(rows):
            excel_row = 3 if r == 0 else r + 3
            for c, value in enumerate(record, start=1):
                ws.cell(excel_row, c).value = value or None
    return wb


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", help="filled v1.0 full template (.xlsx), or a folder of CSV sheets")
    parser.add_argument("-o", "--output", help="v2.0.0 workbook to write (default: <source>_v2.xlsx)")
    args = parser.parse_args()
    source = args.source
    if not os.path.exists(source):
        raise SystemExit(f"No such file: {source}")
    if args.output:
        output = args.output
    elif os.path.isdir(source):
        output = source.rstrip("\\/") + "_v2.xlsx"
    else:
        stem, _ = os.path.splitext(source)
        output = stem + "_v2.xlsx"
    if os.path.abspath(output) == os.path.abspath(source):
        raise SystemExit("Refusing to overwrite the input. Pass a different -o path.")

    if os.path.isdir(source):
        wb = workbook_from_csv_dir(source)
    else:
        wb = load_workbook(source)
    report = []
    convert(wb, report)
    wb.save(output)
    report_path = os.path.splitext(output)[0] + ".changes.txt"
    with open(report_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(report) + "\n")
    print(f"Wrote {output}")
    print(f"Wrote {report_path}")
    for line in report:
        print(line)


if __name__ == "__main__":
    main()
