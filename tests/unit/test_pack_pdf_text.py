"""A pack's PDF table reads in full: no header or reason cut short (audit EN-10)."""

from __future__ import annotations

import io

import pypdf

from eurogas_nexus.core.report_files import pdf_document


def _text(pdf: bytes) -> str:
    return "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf)).pages)


def test_a_column_sized_to_its_text_shows_the_text_whole():
    # The column is exactly as wide as "Hub" and "no_mark": a rounding error cut them to
    # "H.." and "no_ma..".
    pdf = pdf_document(title="t", sections=[{
        "heading": "Deals not valued", "columns": ["Deal", "Hub", "Period", "Reason"],
        "rows": [["ICE:9100001", "TTF", "Dec-26", "no_mark"]], "numeric": [False] * 4}])
    text = _text(pdf)
    assert "Deal Hub Period Reason" in text and "no_mark" in text
    assert ".." not in text


def test_a_squeezed_column_wraps_its_text_instead_of_cutting_it():
    reason = "no mark held for a delivery month of this deal " * 3
    columns = ["Deal", "Reason"] + [f"Column {i}" for i in range(14)]
    pdf = pdf_document(title="t", sections=[{
        "heading": "h", "columns": columns,
        "rows": [["ICE:1", reason.strip()] + ["12,345.00"] * 14],
        "numeric": [False, False] + [True] * 14}])
    text = _text(pdf)
    assert ".." not in text
    assert " ".join(text.split()).count("no mark held for a delivery month of this deal") == 3


def test_the_chinese_pack_draws_no_character_its_font_lacks():
    pdf = pdf_document(title="每日风险报告", subtitle="交易台估算 · 账簿：全部账簿",
                       sections=[], footer="交易台估算", caveat="决策支持", cjk=True)
    text = _text(pdf)
    assert "·" not in text and "交易台估算 | 账簿：全部账簿" in text
    assert "交易台估算 | 决策支持" in text


def test_every_file_level_reason_has_its_chinese_text():
    """Review of EN-10: a whole-file problem reads in Chinese too, never the parser's English."""

    from eurogas_nexus.application.daily_pack import problem_text

    for code, value, expected in (
        ("columns_missing", "venue_trade_id, price", "文件缺少版式所需的列：venue_trade_id, price"),
        ("column_count", "12 / 10", "单元格数多于表头列数：12 / 10"),
        ("file_empty", None, "文件没有表头行"),
        ("file_unreadable", None, "不是分隔符文件"),
        ("file_too_large", None, "文件行数超过读取上限"),
    ):
        problem = {"code": code, "value": value, "message": "English sentence"}
        assert problem_text("zh-CN", problem) == expected, code
        assert problem_text("en", problem) == "English sentence"


def _text_positions(pdf: bytes) -> list[list[float]]:
    """Per page, the height of every text drawn (``... Td``)."""

    import re

    pages = []
    for page in pypdf.PdfReader(io.BytesIO(pdf)).pages:
        content = page.get_contents().get_data().decode("latin-1")
        pages.append([float(y) for _x, y in re.findall(r"([\d.]+) ([\d.]+) Td", content)])
    return pages


def test_no_row_is_drawn_past_the_bottom_margin_and_a_header_never_stands_alone():
    """Review of EN-10: a three-line header near the page end goes to the next page with its
    first row, and a 900-character reason taller than the room left is split with a visible
    continuation instead of running off the page."""

    from eurogas_nexus.core.report_files import MARGIN

    filler = {"heading": "Filler", "columns": ["Line"], "rows": [[str(i)] for i in range(31)],
              "numeric": [False]}
    columns = ["Deal", "Reason"] + [f"Guarantee expiry date column {i}" for i in range(9)]
    reason = ("no mark held for a delivery month " * 30)[:900]
    table = {"heading": "Deals not valued", "columns": columns,
             "rows": [["ICE:1", reason] + ["1.00"] * 9, ["ICE:2", "short"] + ["2.00"] * 9],
             "numeric": [False, False] + [True] * 9}
    pdf = pdf_document(title="t", sections=[filler, table])
    bottom = MARGIN + 24
    footer = MARGIN + 4
    for heights in _text_positions(pdf):
        assert all(y >= bottom - 1 or abs(y - footer) < 0.01 for y in heights), heights
    text = _text(pdf)
    assert "(continued on the next page)" in text
    words = " ".join(text.split())
    # Every word of the reason is drawn, none cut (pages interleave their footer and header).
    assert words.split().count("delivery") == reason.split().count("delivery") == 26
    assert ".." not in text
    # On every page a table header is drawn, a row's line is drawn below it, and the
    # section's heading moved with it.
    import re

    for page in pypdf.PdfReader(io.BytesIO(pdf)).pages:
        content = page.get_contents().get_data().decode("latin-1")
        ops = re.findall(r"BT /(F\d) ([\d.]+) Tf [\d.]+ ([\d.]+) Td \((.*?)\) Tj ET", content)
        header = [float(y) for font, size, y, _t in ops if font == "F2" and size == "7.5"]
        rows = [float(y) for font, size, y, _t in ops if font == "F1" and size == "7.5"]
        if header:
            assert rows and min(rows) < min(header), "a header stands alone at the page foot"
        headings = [t for _f, size, _y, t in ops if size == "10.5"]
        if "Deals not valued" in headings:
            assert any("Guarantee" in t for _f, _s, _y, t in ops)
