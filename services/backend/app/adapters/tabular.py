"""UTF-8 CSV evidence. Row numbers count records, including the header."""

import csv
from io import StringIO


def parse(data):
    if len(data) > 4 * 1024 * 1024:
        raise ValueError("CSV_SIZE_LIMIT")
    try:
        text = data.decode("utf-8-sig")
        if "\x00" in text:
            raise ValueError("INVALID_CSV")
        reader = csv.reader(StringIO(text, newline=""), strict=True)
        headers = next(reader)
        if (
            not 1 <= len(headers) <= 100
            or not all(h.strip() for h in headers)
            or len(set(headers)) != len(headers)
            or sum(map(len, headers)) > 1200
        ):
            raise ValueError("INVALID_CSV_HEADER")
        items = []
        previous_line = reader.line_num
        stream = StringIO(text, newline="")
        for _ in range(previous_line):
            stream.readline()
        for row, values in enumerate(reader, 2):
            if len(values) != len(headers):
                raise ValueError("INVALID_CSV_ROW")
            if len(items) + len(values) + 1 > 8000:
                raise ValueError("CSV_ITEM_LIMIT")
            raw = "".join(stream.readline() for _ in range(reader.line_num - previous_line))
            previous_line = reader.line_num
            for column, quote in enumerate([raw.removesuffix("\n").removesuffix("\r"), *values]):
                locator = f"R{row}C{column}" if column else f"R{row}"
                attributes = {"row": row, "column": column or None, "headers": headers}
                if "procurement_item_id" in headers:
                    attributes["procurement_item_id"] = values[headers.index("procurement_item_id")]
                items.append(
                    {
                        "key": locator,
                        "label": f"{locator} {headers[column - 1] if column else values[0]}"[:120],
                        "layer": "cells" if column else "rows",
                        "geometry": None,
                        "page": None,
                        "locator_type": "csv_cell" if column else "csv_row",
                        "locator": locator,
                        "quote": quote or None,
                        "attributes": attributes,
                    }
                )
        if not items:
            raise ValueError("EMPTY_CSV")
    except (UnicodeDecodeError, StopIteration, csv.Error):
        raise ValueError("INVALID_CSV") from None
    return {
        "items": items,
        "warnings": [],
        "unsupported_count": 0,
        "unit": "unknown",
        "axis": "y_up",
        "metres_per_unit": None,
    }
