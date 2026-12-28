import re


def _cells(row: str) -> list[str]:
    row = row.strip().removeprefix("|")
    if row.endswith("|") and not row.endswith("\\|"):
        row = row[:-1]
    # "\|" is a pipe character inside a cell, not the end of the cell.
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", row)]


def markdown_table_to_json(table: str) -> list[dict[str, str]]:
    """Convert a Markdown table to one dict per row, keyed by the column headers.

    A row that is too short gets empty text in the missing columns. The table ends at the first empty line.
    """
    table_only = re.split(r"\n[ \t]*\n", table.replace("\r\n", "\n").strip())[0]
    rows = [_cells(line) for line in table_only.splitlines()]
    if not rows:
        return []
    if len(rows) < 2 or not all(re.fullmatch(r":?-+:?", cell) for cell in rows[1]):
        raise ValueError("Not a Markdown table: the second line must look like |---|---|")
    headers = rows[0]
    return [dict(zip(headers, row + [""] * len(headers))) for row in rows[2:]]
