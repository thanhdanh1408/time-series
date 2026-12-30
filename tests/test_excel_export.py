import csv
from io import BytesIO, StringIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from lab.excel_export import excel_response, export_response


def test_excel_preserves_types_and_missing_values():
    row = {"boot_id": "0000123", "value": 30.25, "label": 0, "message": "=1+2"}
    fields = [*row, "missing"]
    result = excel_response([row], fields, "example", "Test")
    assert result.headers["Content-Disposition"].endswith('"example.xlsx"')
    with ZipFile(BytesIO(result.body)) as archive:
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    assert sheet.find(".//{*}autoFilter").get("ref") == "A1:E2"
    assert sheet.find(".//{*}pane").get("state") == "frozen"
    cells = sheet.findall(".//{*}row[@r='2']/{*}c")
    assert [c.get("r") for c in cells] == ["A2", "B2", "C2", "D2"]
    assert ["".join(c.itertext()) for c in cells] == ["0000123", "30.25", "0", "=1+2"]
    assert cells[1].find("{*}v") is not None
    assert sheet.find(".//{*}f") is None


@pytest.mark.parametrize("sheet,fields", [
    ("PeMS", ("y_true", "label_background", "label_positive_spike",
              "isolation_forest_label", "lstm_autoencoder_label")),
    ("ESP32-SHT31", ("sensor_ok", "sensor_read_error", "sensor_not_found",
                     "isolation_forest_label", "lstm_autoencoder_label")),
])
def test_excel_follows_own_csv_labels(sheet, fields):
    # Row dictionary order must not dictate the exported column order.
    rows = [dict(zip(reversed(fields), values)) for values in
            [(None, None, 0, 1, 0), (0, 1, 1, 0, 1)]]
    options = dict(filename="sample", sheet_name=sheet)
    raw = export_response(rows, fields, format="csv", **options).body
    expected = list(csv.reader(StringIO(raw.decode("utf-8-sig"))))
    assert expected[0] == list(fields)
    xlsx = export_response(rows, fields, format="xlsx", **options).body
    with ZipFile(BytesIO(xlsx)) as archive:
        root = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    for row, values in zip(root.findall(".//{*}sheetData/{*}row"), expected, strict=True):
        cells = {c.get("r"): "".join(c.itertext()) for c in row}
        assert [cells.get(chr(65+i)+row.get("r"), "") for i in range(len(fields))] == values
