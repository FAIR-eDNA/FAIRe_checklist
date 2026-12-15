"""Rewrite a filled v1.0 / v1.0.1 / v1.0.2 workbook for v2.0.0 (#159).

Run from the repository root (pip install pyyaml openpyxl):

    python doc_gen_scripts/migrate_v1_to_v2.py filled.xlsx -o filled_v2.xlsx
    python doc_gen_scripts/migrate_v1_to_v2.py filled.xlsx -o filled_v2.xlsx --checkls-ver doi:10.5281/zenodo.23573670

A folder of CSV files, one per sheet, works in place of the workbook. Each CSV is
copied in as its own sheet. A project CSV needs a header with term_name and
project_level. Other CSVs have term names in the first row.

The script edits the sheets and columns that are actually in the file. It does
not add the tabs from the blank full template. A tab renamed with a suffix, such
as sampleMetadata_eSEMA3, is still recognised. projectMetadata may have
project_level plus one column per assay (assay1, assay2, ...); the assay_name
row names the assay of each column.

Renames and merges are read from each slot's aliases. These are not aliases, so
they are written here and are the parts to edit as the model changes:

- SIZE_SWAP: v1.0 size_frac_low was the pre-filter. Rename that column to
  size_frac_up first, then rename size_frac to size_frac_low. The other order
  overwrites one column with the other.
- DEFINITION_CHANGED: confidence_score is renamed from its alias, and the report
  warns that the definition changed (#150).
- move_pcr_rep: one value is copied onto every sampleMetadata row. Differing
  assay values are left on the project sheet and listed. sampleMetadata has no
  assay column, so those cannot be assigned to a sample.
- move_pcr2_plate_id: one value is copied onto every experimentRunMetadata row.
  When the values differ by assay, each one is copied onto the rows whose
  assay_name matches. If that tab is missing, the values stay and the report
  says so.
- drop_sample_assay_name: the assay_name column is removed from sampleMetadata
  and every value is listed. It is not copied anywhere.

Two filled master-mix cells are joined with "; ". The checklist uses " | " for a
list, so that character is not used here. A value is never cleared unless the
report says where it went, or lists it before the column is dropped.
"""
import argparse
import csv
import os

import yaml
from openpyxl import Workbook, load_workbook

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLOTS = os.path.join(ROOT, "slots")
SKIP_SHEETS = {"README", "Drop-down values"}
META_HEADERS = {"requirement_level_code", "section", "term_name"}
JOIN = "; "

# (old name, new name), in this order. See the module docstring.
SIZE_SWAP = (("size_frac_low", "size_frac_up"), ("size_frac", "size_frac_low"))

# Shown in the report when this old name is found. The rename itself comes from aliases.
DEFINITION_CHANGED = {
    "confidence_score": "the definition changed, so this number may not mean what it did in v1.0 (#150)",
}


def text(value):
    if value is None:
        return ""
    return str(value).strip()


def filled(value):
    return value if text(value) else None


def kept_values(values):
    """Original values, in order, without empties or exact repeats."""
    kept = []
    for value in values:
        if filled(value) is None:
            continue
        if all(text(value) != text(existing) for existing in kept):
            kept.append(value)
    return kept


def join_kept(kept):
    if not kept:
        return None
    if len(kept) == 1:
        return kept[0]
    return JOIN.join(text(value) for value in kept)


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


def sheets_named(wb, name):
    """The template tab, or the same tab with a suffix (sampleMetadata_eSEMA3)."""
    prefix = name + "_"
    return [ws for ws in wb.worksheets if ws.title == name or ws.title.startswith(prefix)]


def is_project(ws):
    headers = {text(ws.cell(1, column).value) for column in range(1, ws.max_column + 1)}
    return "term_name" in headers and "project_level" in headers


def is_data(ws):
    if ws.title in SKIP_SHEETS or is_project(ws):
        return False
    row = 3 if text(ws.cell(1, 1).value).startswith("#") else 1
    return any(text(ws.cell(row, column).value) for column in range(1, ws.max_column + 1))


def project_sheets(wb):
    return [ws for ws in wb.worksheets if ws.title not in SKIP_SHEETS and is_project(ws)]


def name_row(ws):
    if text(ws.cell(1, 1).value).startswith("#"):
        return 3
    return 1


def first_data_row(ws):
    if text(ws.cell(1, 1).value).startswith("#"):
        return 4
    return 2


def header_column(ws, header, row=1):
    for column in range(1, ws.max_column + 1):
        if text(ws.cell(row, column).value) == header:
            return column
    return None


def term_column(ws):
    return header_column(ws, "term_name")


def value_columns(ws):
    """project_level, then any per-assay columns (assay1, assay2, ...)."""
    columns = []
    for column in range(1, ws.max_column + 1):
        header = text(ws.cell(1, column).value)
        if header and header not in META_HEADERS:
            columns.append(column)
    return columns


def project_row(ws, term):
    column = term_column(ws)
    if column is None:
        return None
    for row in range(2, ws.max_row + 1):
        if text(ws.cell(row, column).value) == term:
            return row
    return None


def assay_label(ws, column):
    row = project_row(ws, "assay_name")
    if row is None:
        return ""
    return text(ws.cell(row, column).value)


def column_label(ws, column):
    header = text(ws.cell(1, column).value)
    assay = assay_label(ws, column)
    if assay:
        return f"{header} ({assay})"
    return header


def filled_project_cells(ws, term):
    row = project_row(ws, term)
    if row is None:
        return None, []
    found = []
    for column in value_columns(ws):
        value = ws.cell(row, column).value
        if filled(value) is not None:
            found.append((column, value))
    return row, found


def name_cells(ws):
    if is_project(ws):
        column = term_column(ws)
        for row in range(2, ws.max_row + 1):
            yield ws.cell(row, column)
        return
    row = name_row(ws)
    for column in range(1, ws.max_column + 1):
        yield ws.cell(row, column)


def names_present(ws):
    return {text(cell.value) for cell in name_cells(ws)} - {""}


def column_named(ws, name):
    return header_column(ws, name, name_row(ws))


def header_columns(ws):
    columns = {}
    row = name_row(ws)
    for column in range(1, ws.max_column + 1):
        name = text(ws.cell(row, column).value)
        if name and name not in columns:
            columns[name] = column
    return columns


def rows_with_key(ws, key_name):
    key = column_named(ws, key_name) or 1
    return [row for row in range(first_data_row(ws), ws.max_row + 1) if text(ws.cell(row, key).value)]


def rename_term(ws, old, new, report):
    cells = [cell for cell in name_cells(ws) if text(cell.value) == old]
    if not cells:
        return
    if new in names_present(ws):
        report.append(f"{ws.title}: left {old} in place; {new} is already on this sheet")
    else:
        for cell in cells:
            cell.value = new
            report.append(f"{ws.title}: renamed {old} to {new}")
    if old in DEFINITION_CHANGED:
        report.append(f"{ws.title}: {DEFINITION_CHANGED[old]}")


def merge_project(ws, new, olds, report):
    snapshots = []
    for name in olds:
        row = project_row(ws, name)
        if row is None:
            continue
        snapshots.append((name, row, {column: ws.cell(row, column).value for column in value_columns(ws)}))
    if not snapshots:
        return
    new_row = project_row(ws, new)
    if new_row is None:
        renamed_from, new_row, _ = snapshots[0]
        ws.cell(new_row, term_column(ws)).value = new
        report.append(f"{ws.title}: {renamed_from} is now {new}")
        already = False
    else:
        already = True
    for column in value_columns(ws):
        values = []
        if already:
            values.append(ws.cell(new_row, column).value)
        values.extend(cells[column] for _, _, cells in snapshots)
        kept = kept_values(values)
        if any(filled(value) is not None for value in values):
            ws.cell(new_row, column).value = join_kept(kept)
        label = column_label(ws, column)
        for name, _, cells in snapshots:
            if filled(cells[column]) is not None:
                report.append(f"{ws.title} {label}: {name} {text(cells[column])!r} -> {new}")
        if len(kept) > 1:
            report.append(f"{ws.title} {label}: {new} joined different values with {JOIN!r}")
        for name, row, cells in snapshots:
            if row == new_row or filled(cells[column]) is None:
                continue
            report.append(f"{ws.title}: cleared {name} {label} after merging into {new}")
            ws.cell(row, column).value = None


def merge_data(ws, new, olds, report):
    columns = header_columns(ws)
    sources = [name for name in olds if name in columns]
    if not sources:
        return
    keep_name = new if new in columns else sources[0]
    keep = columns[keep_name]
    others = [columns[name] for name in sources if columns[name] != keep]
    ws.cell(name_row(ws), keep).value = new
    joined_rows = []
    for row in range(first_data_row(ws), ws.max_row + 1):
        values = [ws.cell(row, column).value for column in [keep, *others]]
        kept = kept_values(values)
        if any(filled(value) is not None for value in values):
            ws.cell(row, keep).value = join_kept(kept)
        if len(kept) > 1:
            joined_rows.append(row)
        for column in others:
            ws.cell(row, column).value = None
    report.append(f"{ws.title}: {keep_name} is now {new}")
    for name in sources:
        if columns[name] != keep:
            report.append(f"{ws.title}: merged column {name} into {new}")
    if joined_rows:
        report.append(f"{ws.title}: {new} joined different values with {JOIN!r} on rows {joined_rows}")
    header_rows = (1, 2, 3) if text(ws.cell(1, 1).value).startswith("#") else (name_row(ws),)
    for column in others:
        for row in header_rows:
            ws.cell(row, column).value = None


def ensure_column(ws, name):
    found = column_named(ws, name)
    if found:
        return found
    row = name_row(ws)
    last = 0
    for column in range(1, ws.max_column + 1):
        if text(ws.cell(row, column).value):
            last = column
    ws.cell(row, last + 1).value = name
    return last + 1


def conflicts(ws, rows, column, value, term):
    lines = []
    for row in rows:
        current = ws.cell(row, column).value
        if filled(current) is not None and text(current) != text(value):
            lines.append(
                f"{ws.title} row {row}: kept {term} {text(current)!r}; did not overwrite with {text(value)!r}"
            )
    return lines


def fill_empty(ws, rows, column, value):
    wrote = 0
    for row in rows:
        if filled(ws.cell(row, column).value) is None:
            ws.cell(row, column).value = value
            wrote += 1
    return wrote


def clear_project_cells(ws, row, columns):
    for column in columns:
        ws.cell(row, column).value = None


def move_one_value(src, row, found, term, targets, dest_name, report):
    """Copy the single project value onto each target sheet. targets is (sheet, data rows)."""
    value = found[0][1]
    labels = [f"{column_label(src, column)} {text(cell)!r}" for column, cell in found]
    if not targets:
        report.append(f"{src.title}: left {term} {text(value)!r} in place; no {dest_name} sheet")
        for label in labels:
            report.append(f"  {label}")
        return
    blocked = []
    for ws, rows in targets:
        column = column_named(ws, term)
        if column is not None:
            blocked.extend(conflicts(ws, rows, column, value, term))
    if blocked:
        report.extend(blocked)
        report.append(f"{src.title}: left {term} {text(value)!r} in place")
        return
    if not any(rows for _, rows in targets):
        report.append(f"{src.title}: left {term} {text(value)!r} in place; destination has no data rows")
        return
    copied = 0
    for ws, rows in targets:
        copied += fill_empty(ws, rows, ensure_column(ws, term), value)
    clear_project_cells(src, row, [column for column, _ in found])
    names = ", ".join(ws.title for ws, _ in targets)
    report.append(f"moved {term} {text(value)!r} from {src.title} to {names} ({copied} row(s)); project cells cleared")
    for label in labels:
        report.append(f"  {label}")


def distinct_values(found):
    distinct = []
    for _, value in found:
        if all(text(value) != text(existing) for existing in distinct):
            distinct.append(value)
    return distinct


def move_pcr_rep(wb, report):
    samples = [(ws, rows_with_key(ws, "samp_name")) for ws in sheets_named(wb, "sampleMetadata")]
    for src in project_sheets(wb):
        row, found = filled_project_cells(src, "pcr_rep")
        if row is None:
            continue
        if not found:
            report.append(f"{src.title}: pcr_rep is empty; not copied")
            continue
        if len(distinct_values(found)) > 1:
            report.append(
                f"{src.title}: left pcr_rep in place. Values differ by assay, and sampleMetadata has no assay column."
            )
            for column, value in found:
                report.append(f"  {column_label(src, column)}: {text(value)!r}")
            continue
        move_one_value(src, row, found, "pcr_rep", samples, "sampleMetadata", report)


def run_rows(ws):
    start = first_data_row(ws)
    keys = [column_named(ws, "samp_name") or 1]
    assay = column_named(ws, "assay_name")
    if assay is not None:
        keys.append(assay)
    rows = []
    for row in range(start, ws.max_row + 1):
        if any(text(ws.cell(row, column).value) for column in keys):
            rows.append(row)
    return rows


def move_pcr2_plate_id(wb, report):
    runs = sheets_named(wb, "experimentRunMetadata")
    for src in project_sheets(wb):
        row, found = filled_project_cells(src, "pcr2_plate_id")
        if row is None:
            continue
        if not found:
            report.append(f"{src.title}: pcr2_plate_id is empty; not copied")
            continue
        if not runs:
            report.append(f"{src.title}: left pcr2_plate_id in place; no experimentRunMetadata sheet")
            for column, value in found:
                report.append(f"  {column_label(src, column)}: {text(value)!r}")
            continue
        if len(distinct_values(found)) == 1:
            move_one_value(src, row, found, "pcr2_plate_id", [(ws, run_rows(ws)) for ws in runs], "experimentRunMetadata", report)
            continue
        for column, value in found:
            assay = assay_label(src, column)
            if not assay:
                report.append(
                    f"{src.title}: left pcr2_plate_id {text(value)!r} in {column_label(src, column)}; "
                    "that column has no assay name"
                )
                continue
            destinations = []
            unnamed = []
            for ws in runs:
                assay_column = column_named(ws, "assay_name")
                if assay_column is None:
                    unnamed.append(ws.title)
                    continue
                for data_row in run_rows(ws):
                    if text(ws.cell(data_row, assay_column).value) == assay:
                        destinations.append((ws, data_row))
            if not destinations:
                where = ", ".join(unnamed) if unnamed else "no row"
                report.append(
                    f"{src.title}: left pcr2_plate_id {text(value)!r} for {assay}; "
                    f"experimentRunMetadata has no matching assay_name ({where})"
                )
                continue
            blocked = []
            for ws, data_row in destinations:
                plate_column = column_named(ws, "pcr2_plate_id")
                if plate_column is not None:
                    blocked.extend(conflicts(ws, [data_row], plate_column, value, "pcr2_plate_id"))
            if blocked:
                report.extend(blocked)
                report.append(f"{src.title}: left pcr2_plate_id {text(value)!r} for {assay}")
                continue
            copied = 0
            for ws, data_row in destinations:
                copied += fill_empty(ws, [data_row], ensure_column(ws, "pcr2_plate_id"), value)
            src.cell(row, column).value = None
            report.append(
                f"moved pcr2_plate_id {text(value)!r} for {assay} from {src.title} "
                f"({copied} row(s)); project cell cleared"
            )


def drop_sample_assay_name(wb, report):
    for ws in sheets_named(wb, "sampleMetadata"):
        column = column_named(ws, "assay_name")
        if column is None:
            continue
        found = []
        for row in rows_with_key(ws, "samp_name"):
            value = ws.cell(row, column).value
            if filled(value) is not None:
                found.append((row, value))
        last = max(ws.max_row, name_row(ws))
        for row in range(1, last + 1):
            ws.cell(row, column).value = None
        report.append(f"{ws.title}: dropped assay_name")
        for row, value in found:
            report.append(f"  row {row}: {text(value)!r}")
        if not found:
            report.append("  column was empty")


def update_checkls_ver(wb, doi, report):
    for ws in project_sheets(wb):
        row, found = filled_project_cells(ws, "checkls_ver")
        if row is None:
            continue
        if not doi:
            report.append(f"{ws.title}: left checkls_ver in place; v2.0 needs the release DOI (pass --checkls-ver)")
            for column, value in found:
                report.append(f"  {column_label(ws, column)}: {text(value)!r}")
            if not found:
                report.append("  every value cell is empty")
            continue
        targets = [column for column, _ in found]
        if not targets:
            project_level = header_column(ws, "project_level")
            targets = [project_level or value_columns(ws)[0]]
        for column in targets:
            old = ws.cell(row, column).value
            ws.cell(row, column).value = doi
            report.append(f"{ws.title} {column_label(ws, column)}: checkls_ver {text(old)!r} -> {doi!r}")


def convert(wb, report, checkls_ver):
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
    move_pcr_rep(wb, report)
    move_pcr2_plate_id(wb, report)
    drop_sample_assay_name(wb, report)
    update_checkls_ver(wb, checkls_ver, report)
    if not report:
        report.append("No changes.")


def workbook_from_csv_dir(folder):
    paths = [os.path.join(folder, name) for name in sorted(os.listdir(folder)) if name.lower().endswith(".csv")]
    if not paths:
        raise SystemExit(f"No CSV files in {folder}")
    wb = Workbook()
    wb.remove(wb.active)
    for path in paths:
        title = os.path.splitext(os.path.basename(path))[0][:31]
        with open(path, newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.reader(handle))
        ws = wb.create_sheet(title)
        for row_number, record in enumerate(rows, start=1):
            for column, value in enumerate(record, start=1):
                ws.cell(row_number, column).value = value or None
    return wb


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", help="filled v1.0 workbook (.xlsx), or a folder of CSV sheets")
    parser.add_argument("-o", "--output", help="workbook to write (default: <source>_v2.xlsx)")
    parser.add_argument("--checkls-ver", help="DOI to write into checkls_ver. If omitted, the v1.0 value is left and reported.")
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
    convert(wb, report, args.checkls_ver)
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
