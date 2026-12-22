"""Minimal PDF writer for governed ETL reports.

Uses the same dependency-free PDF 1.4 technique already used by the application's
other report exports. It renders plain text only; no external PDF library is needed.
"""

from __future__ import annotations

from collections.abc import Sequence

LINES_PER_PAGE = 55


def _escape(text: str) -> bytes:
    cleaned = str(text).encode("latin-1", errors="replace").decode("latin-1")
    cleaned = "".join(ch if ch == "\t" or ord(ch) >= 32 else "?" for ch in cleaned)
    cleaned = cleaned.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return cleaned.encode("latin-1")


def build_pdf(lines: Sequence[str]) -> bytes:
    """Return a PDF document containing the supplied lines, paginated."""
    pages = [list(lines[index : index + LINES_PER_PAGE]) for index in range(0, len(lines), LINES_PER_PAGE)]
    if not pages:
        pages = [["No report data is available."]]

    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    page_numbers: list[int] = []
    for index, page_lines in enumerate(pages):
        content_number = 4 + 2 * index
        page_number = content_number + 1
        page_numbers.append(page_number)
        chunks: list[bytes] = []
        for line_index, line in enumerate(page_lines):
            y_position = 760 - 13 * line_index
            chunks.append(
                b"BT /F1 9 Tf 34 "
                + str(y_position).encode("ascii")
                + b" Td ("
                + _escape(line)
                + b") Tj ET"
            )
        content = b"\n".join(chunks)
        objects[content_number] = (
            b"<< /Length "
            + str(len(content)).encode("ascii")
            + b" >>\nstream\n"
            + content
            + b"\nendstream"
        )
        objects[page_number] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_number} 0 R >>"
        ).encode("ascii")
    objects[2] = (
        f"<< /Type /Pages /Kids [{' '.join(f'{number} 0 R' for number in page_numbers)}] "
        f"/Count {len(page_numbers)} >>"
    ).encode("ascii")

    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out.extend(f"{number} 0 obj\n".encode("ascii"))
        out.extend(objects[number])
        out.extend(b"\nendobj\n")
    xref_offset = len(out)
    size = max(objects) + 1
    out.extend(f"xref\n0 {size}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for number in range(1, size):
        out.extend(f"{offsets[number]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)
