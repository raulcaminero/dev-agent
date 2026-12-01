from reports.csv_exporter import export_rows


def test_simple_csv():
    out = export_rows(["name", "age"], [["Ana", 30]])
    assert "name,age" in out
    assert "Ana,30" in out
