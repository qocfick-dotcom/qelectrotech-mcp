"""Normalize legacy XLS/CSV IO lists and bind addresses to semantic ports."""
from __future__ import annotations

import csv
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .model import ElectricalProject


ADDRESS = re.compile(r"^\s*([IQ])\s*(\d+)\s*\.\s*(\d+)\s*$",
                     re.IGNORECASE)


@dataclass(frozen=True)
class IORecord:
    address: str
    direction: str
    function: str
    english: str = ""
    module: str = ""
    source_row: int = 0
    spare: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_address(value: Any) -> str:
    match = ADDRESS.match(str(value or ""))
    if not match:
        return ""
    return f"{match.group(1).upper()}{int(match.group(2))}.{int(match.group(3))}"


def _rows_xls(path: Path) -> list[list[Any]]:
    try:
        import xlrd
    except ImportError as exc:
        raise RuntimeError(
            "reading .xls requires xlrd; install the qet-mcp IO optional "
            "dependency or convert the source to CSV") from exc
    book = xlrd.open_workbook(str(path), on_demand=True)
    sheet = book.sheet_by_index(0)
    rows = [sheet.row_values(index) for index in range(sheet.nrows)]
    book.release_resources()
    return rows


def _rows_csv(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    text = None
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            pass
    if text is None:
        raise UnicodeError("CSV is not UTF-8, GB18030 or UTF-16")
    return list(csv.reader(text.splitlines()))


def _cell(row: list[Any], column: int) -> str:
    return str(row[column]).strip() if column < len(row) else ""


def _header_columns(rows: list[list[Any]]) -> tuple[int, int]:
    for row in rows[:30]:
        cells = [str(value).strip().upper() for value in row]
        inputs = [index for index, value in enumerate(cells)
                  if value in {"DI", "INPUT", "INPUTS"}]
        outputs = [index for index, value in enumerate(cells)
                   if value in {"DO", "OUTPUT", "OUTPUTS"}]
        if inputs and outputs:
            return inputs[0], outputs[0]
    # Common six-column I/O list: address/function/English repeated.
    return 0, 3


def parse_io_list(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.suffix.lower() == ".xls":
        rows = _rows_xls(source)
    elif source.suffix.lower() == ".csv":
        rows = _rows_csv(source)
    else:
        raise ValueError("IO list must be legacy .xls or .csv")
    input_col, output_col = _header_columns(rows)
    records: list[IORecord] = []
    module = {"input": "", "output": ""}
    invalid: list[dict[str, Any]] = []
    for row_number, row in enumerate(rows, 1):
        for direction, column, prefix in (
                ("input", input_col, "I"), ("output", output_col, "Q")):
            raw_address = _cell(row, column)
            address = normalize_address(raw_address)
            if address:
                if not address.startswith(prefix):
                    invalid.append({
                        "row": row_number, "value": raw_address,
                        "reason": f"{direction} column contains {address}",
                    })
                    continue
                function = _cell(row, column + 1)
                records.append(IORecord(
                    address, direction, function,
                    english=_cell(row, column + 2),
                    module=module[direction],
                    source_row=row_number,
                    spare=not bool(function),
                ))
            elif raw_address and not any(token in raw_address.upper()
                                         for token in (
                                             "DI", "DO", "INPUT", "OUTPUT",
                                             "I/O", "PROJECT", "CPU")):
                # Non-address cells immediately before an address block are
                # module names. Do not classify ordinary headings as modules.
                nearby = [
                    normalize_address(_cell(rows[index], column))
                    for index in range(row_number, min(len(rows),
                                                      row_number + 3))
                ]
                if any(nearby):
                    module[direction] = raw_address
    counts: dict[str, int] = {}
    for record in records:
        counts[record.address] = counts.get(record.address, 0) + 1
    duplicates = sorted(address for address, count in counts.items()
                        if count > 1)
    records.sort(key=lambda item: (
        item.direction,
        int(item.address[1:].split(".")[0]),
        int(item.address.split(".")[1]),
    ))
    return {
        "source": str(source),
        "sheet": 0,
        "records": [item.to_dict() for item in records],
        "summary": {
            "records": len(records),
            "inputs": sum(item.direction == "input" for item in records),
            "outputs": sum(item.direction == "output" for item in records),
            "spares": sum(item.spare for item in records),
            "duplicates": len(duplicates),
            "invalid": len(invalid),
        },
        "duplicates": duplicates,
        "invalid": invalid,
    }


def bind_io_records(project: ElectricalProject,
                    parsed: dict[str, Any]) -> dict[str, Any]:
    ports_by_address: dict[str, list[str]] = {}
    for port in project.ports:
        address = normalize_address(port.name)
        if address:
            ports_by_address.setdefault(address, []).append(port.id)
    bindings = []
    unmatched = []
    ambiguous = []
    for record in parsed["records"]:
        candidates = sorted(ports_by_address.get(record["address"], []))
        if len(candidates) == 1:
            bindings.append({
                "address": record["address"],
                "port_id": candidates[0],
                "function": record["function"],
                "direction": record["direction"],
            })
        elif not candidates:
            unmatched.append(record["address"])
        else:
            ambiguous.append({
                "address": record["address"], "ports": candidates,
            })
    return {
        "summary": {
            "records": len(parsed["records"]),
            "bound": len(bindings),
            "unmatched": len(unmatched),
            "ambiguous": len(ambiguous),
        },
        "bindings": bindings,
        "unmatched": sorted(unmatched),
        "ambiguous": ambiguous,
    }
