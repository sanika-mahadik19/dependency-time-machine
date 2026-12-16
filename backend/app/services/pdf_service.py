from __future__ import annotations

import textwrap


def _escape_pdf_text(value: str) -> str:
    """Escape characters for PDF literal strings while staying ASCII-safe."""
    cleaned = value.encode("latin-1", "replace").decode("latin-1")
    return cleaned.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def render_markdown_to_pdf(title: str, markdown_body: str, payload_hash: str) -> bytes:
    """Generate a valid, multi-page PDF 1.4 document from report markdown using stdlib only."""
    raw_lines: list[tuple[str, bool]] = [
        (title, True),
        (f"Payload SHA-256: {payload_hash}", False),
        ("-" * 78, False),
    ]

    for line in markdown_body.splitlines():
        stripped = line.rstrip()
        if not stripped:
            raw_lines.append(("", False))
            continue
        is_heading = stripped.startswith("#")
        text = stripped.lstrip("# ").replace("**", "").replace("`", "")
        wrapped = textwrap.wrap(text, width=86) or [text]
        for part in wrapped:
            raw_lines.append((part, is_heading))

    lines_per_page = 46
    pages_lines = [
        raw_lines[i : i + lines_per_page]
        for i in range(0, max(1, len(raw_lines)), lines_per_page)
    ]

    # Object allocation:
    # 1: Catalog, 2: Pages, 3: Font Helvetica, 4: Font Helvetica-Bold
    # 5..: alternating Page and Content stream objects
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder
    pages_id = add_obj(b"")  # placeholder
    font_regular_id = add_obj(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    )
    font_bold_id = add_obj(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"
    )

    page_ids: list[int] = []
    total_pages = len(pages_lines)
    for page_idx, page_lines in enumerate(pages_lines, start=1):
        stream_cmds = ["BT", "/F1 10 Tf", "48 756 Td", "14 TL"]
        for idx, (text, is_heading) in enumerate(page_lines):
            font_ref = "/F2 11 Tf" if (is_heading or (page_idx == 1 and idx == 0)) else "/F1 9.5 Tf"
            stream_cmds.append(font_ref)
            stream_cmds.append(f"({_escape_pdf_text(text)}) Tj")
            stream_cmds.append("T*")
        stream_cmds.append(
            f"/F1 8 Tf 0 -10 Td (Dependency Time Machine — Page {page_idx} of {total_pages}) Tj"
        )
        stream_cmds.append("ET")
        stream_bytes = "\n".join(stream_cmds).encode("latin-1", "replace")
        content_id = add_obj(
            b"<< /Length "
            + str(len(stream_bytes)).encode("ascii")
            + b" >>\nstream\n"
            + stream_bytes
            + b"\nendstream"
        )
        page_id = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_regular_id} 0 R /F2 {font_bold_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    objects[pages_id - 1] = (
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for obj_num, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{obj_num} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)
