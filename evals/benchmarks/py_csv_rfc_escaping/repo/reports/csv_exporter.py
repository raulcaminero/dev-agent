from typing import List, Any


def export_rows(headers: List[str], rows: List[List[Any]]) -> str:
    """Export headers and rows to CSV string."""
    lines = [",".join(headers)]
    for row in rows:
        lines.append(",".join(str(cell) for cell in row))
    return "\n".join(lines) + "\n"
