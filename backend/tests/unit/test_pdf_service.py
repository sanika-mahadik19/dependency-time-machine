from __future__ import annotations

from app.services.pdf_service import render_markdown_to_pdf


def test_render_markdown_to_pdf_produces_valid_multipage_pdf() -> None:
    long_markdown = "\n".join(
        [f"# Section {i}\n- Package item-{i}: **HIGH** risk advisory summary." for i in range(40)]
    )
    pdf_bytes = render_markdown_to_pdf(
        "Portfolio Risk Report",
        long_markdown,
        "a" * 64,
    )
    assert pdf_bytes.startswith(b"%PDF-1.4\n")
    assert b"%%EOF" in pdf_bytes
    assert b"/Type /Catalog" in pdf_bytes
    assert b"/Type /Pages" in pdf_bytes
    assert b"Portfolio Risk Report" in pdf_bytes
