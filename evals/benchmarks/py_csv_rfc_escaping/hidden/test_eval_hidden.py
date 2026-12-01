import csv
import io
from reports.csv_exporter import export_rows


def test_csv_roundtrip_special_chars():
    headers = ["name", "note", "optional"]
    rows = [
        ["Doe, Jane", 'Said "hello"', None],
        ["Multi\nLine", "plain", 42],
    ]
    raw = export_rows(headers, rows)
    parsed = list(csv.reader(io.StringIO(raw)))
    assert parsed[0] == ["name", "note", "optional"]
    assert parsed[1] == ["Doe, Jane", 'Said "hello"', ""]
    assert parsed[2] == ["Multi\nLine", "plain", "42"]
