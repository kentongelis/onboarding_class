"""Extraction and chunking (no database or models needed)."""
import docx

from app.ingest import (MAX_TOKENS, OVERLAP_TOKENS, ENC, Block, Section, chunk_document,
                        count_tokens, extract)

MARKDOWN = """# Leave

## Vacation

Full-time employees get 20 vacation days per year.

## Requesting Leave

1. Open the HR portal.

2. Choose the dates.

3. Submit for manager approval.

| Tenure | Days |
| --- | --- |
| 0-2 years | 20 |
| 3+ years | 25 |
"""


def test_markdown_headings_become_section_paths(tmp_path):
    f = tmp_path / "leave.md"
    f.write_text(MARKDOWN)
    sections = extract(str(f))
    assert [s.path for s in sections] == [["Leave", "Vacation"], ["Leave", "Requesting Leave"]]


def test_numbered_list_and_table_stay_as_single_blocks(tmp_path):
    f = tmp_path / "leave.md"
    f.write_text(MARKDOWN)
    blocks = extract(str(f))[1].blocks
    assert len(blocks) == 2
    assert blocks[0].text.count("\n") == 2 and blocks[0].text.startswith("1. Open")  # all 3 steps, despite blank lines
    assert blocks[1].text.startswith("| Tenure") and "3+ years" in blocks[1].text


def test_chunks_are_prefixed_with_title_and_heading_path(tmp_path):
    f = tmp_path / "leave.md"
    f.write_text(MARKDOWN)
    chunks = chunk_document("Employee Handbook", extract(str(f)))
    assert chunks[0].section_path == "Leave > Vacation"
    assert chunks[0].text.startswith("Employee Handbook > Leave > Vacation\n\n")


def _long_section(n_paragraphs=12):
    paras = [Block(f"Paragraph {i}. " + "Employees must follow the travel policy carefully. " * 12)
             for i in range(n_paragraphs)]
    return Section(path=["Travel"], blocks=paras)


def test_long_sections_split_into_chunks_of_at_most_500_tokens():
    chunks = chunk_document("Handbook", [_long_section()])
    assert len(chunks) > 1
    assert all(count_tokens(c.text) <= MAX_TOKENS for c in chunks)


def test_consecutive_chunks_overlap_by_75_tokens():
    chunks = chunk_document("Handbook", [_long_section()])
    prefix = "Handbook > Travel\n\n"
    first_body = chunks[0].text.removeprefix(prefix)
    second_body = chunks[1].text.removeprefix(prefix)
    expected_overlap = ENC.decode(ENC.encode(first_body)[-OVERLAP_TOKENS:])
    assert second_body.startswith(expected_overlap)


def test_a_table_is_moved_whole_to_the_next_chunk_rather_than_split():
    prose = Block("Intro text about expenses. " * 70)  # ~350 tokens
    table = Block("\n".join(["| Item | Limit |"] + [f"| Item {i} | ${i * 10} |" for i in range(25)]))  # ~250 tokens
    chunks = chunk_document("Handbook", [Section(path=["Expenses"], blocks=[prose, table])])
    assert len(chunks) == 2
    assert table.text in chunks[1].text      # the whole table lands in one chunk
    assert "| Item 0 |" not in chunks[0].text  # and none of it was left behind in the first


def test_an_oversized_table_splits_between_rows_never_inside_one():
    rows = [f"| Location {i} | Hotel limit ${100 + i} per night | Meals ${40 + i} |" for i in range(120)]
    chunks = chunk_document("Handbook", [Section(path=["Rates"], blocks=[Block("\n".join(rows))])])
    assert len(chunks) > 1
    assert all(count_tokens(c.text) <= MAX_TOKENS for c in chunks)
    for row in rows:
        assert any(row in c.text for c in chunks)


def test_docx_extraction_keeps_headings_tables_and_lists(tmp_path):
    d = docx.Document()
    d.add_heading("Security", level=1)
    d.add_heading("Passwords", level=2)
    d.add_paragraph("Passwords must be 14 characters.")
    d.add_paragraph("Enable MFA.", style="List Number")
    d.add_paragraph("Store passwords in the manager.", style="List Number")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "System", "Rotation"
    t.cell(1, 0).text, t.cell(1, 1).text = "VPN", "90 days"
    path = tmp_path / "security.docx"
    d.save(path)

    sections = extract(str(path))
    assert sections[-1].path == ["Security", "Passwords"]
    texts = [b.text for b in sections[-1].blocks]
    assert texts == [
        "Passwords must be 14 characters.",
        "Enable MFA.\nStore passwords in the manager.",
        "| System | Rotation |\n| VPN | 90 days |",
    ]


def _make_pdf(pages: list[list[str]]) -> bytes:
    """Build a tiny text-only PDF by hand (so tests need no PDF-writing library)."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        esc = [ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for ln in lines]
        stream = "BT /F1 12 Tf 14 TL 72 720 Td " + " ".join(f"({ln}) Tj T*" for ln in esc) + " ET"
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        content_id = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"

    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def test_pdf_extraction_detects_numbered_headings_and_page_numbers(tmp_path):
    path = tmp_path / "policy.pdf"
    path.write_bytes(_make_pdf([
        ["1 Remote Work", "Employees may work remotely two days a week."],
        ["2 Equipment", "1. Request a laptop from IT.", "2. Sign the equipment form."],
    ]))
    sections = extract(str(path))
    assert [s.path for s in sections] == [["1 Remote Work"], ["2 Equipment"]]
    assert sections[0].blocks[0].page == 1
    assert sections[1].blocks[0].page == 2
    assert sections[1].blocks[0].text == "1. Request a laptop from IT.\n2. Sign the equipment form."
