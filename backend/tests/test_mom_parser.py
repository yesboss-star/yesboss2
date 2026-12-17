"""Reading a meeting's minutes: every action row becomes an item with its owners and date; decisions are not items."""
import io
from datetime import date

from app.core import file_processor as fp
from app.core import mom_parser as mp

ROWS = [
    ("Propose where the helper chats with people (inside Chat or a 4th tab)", "Asha", "17 Dec"),
    ("Finalise the setup questions and document with Mr Rao", "Asha + Ravi", "Start 21 Dec"),
    ("Update the flow diagram (data → finance → goals → tasks)", "Ravi", "21 Dec*"),
    ("Fix the invite repeating 20 times; use the work calendar instead", "Ravi", "21 Dec*"),
    ("Fix spelling errors and soften the welcome message", "Asha", "23 Dec*"),
    ("Keep all bugs updated in the issue log", "Asha + Ravi", "Ongoing"),
    ("Plan the launch party", "Meena", "10 Jan"),
]
HEAD = ["MOM: Weekly Update", "16 Dec 2026, 11:02 am · 1h 38m ·", "Attendees: Mr Rao, Asha, Ravi & Meena"]
DECISIONS = ["Engagement and follow-up matter more than task management.", "Goals come first; tasks flow from goals."]
OPEN = ["Where should the questions sit?"]


def pipe_text() -> str:
    lines = HEAD + ["Key decisions"] + DECISIONS + ["Action items"] + ["# | Action | Owner | Due"]
    lines += [f"{i} | {t} | {o} | {d}" for i, (t, o, d) in enumerate(ROWS, 1)]
    return "\n".join(lines + ["Open points"] + OPEN)


def old_flat_text() -> str:
    """What the Word reader used to write: paragraphs first, then every table row with its cells joined by spaces."""
    lines = HEAD + ["Key decisions"] + DECISIONS + ["Action items", "Open points"] + OPEN
    lines += ["# Action Owner Due"] + [f"{i} {t} {o} {d} " for i, (t, o, d) in enumerate(ROWS, 1)]
    return "\n".join(lines)


def make_docx() -> bytes:
    from docx import Document

    d = Document()
    for p in HEAD + ["Key decisions"] + DECISIONS + ["Action items"]:
        d.add_paragraph(p)
    t = d.add_table(rows=1, cols=4)
    for c, h in zip(t.rows[0].cells, ["#", "Action", "Owner", "Due"]):
        c.text = h
    for i, row in enumerate(ROWS, 1):
        cells = t.add_row().cells
        for c, v in zip(cells, [str(i), *row]):
            c.text = v
    d.add_paragraph("Open points")
    for p in OPEN:
        d.add_paragraph(p)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def check(mom):
    items = mom["action_items"]
    assert len(items) == 7
    assert [i["owners"] for i in items] == [["Asha"], ["Asha", "Ravi"], ["Ravi"], ["Ravi"], ["Asha"], ["Asha", "Ravi"], ["Meena"]]
    assert [i["due"] for i in items] == ["2026-12-17", "2026-12-21", "2026-12-21", "2026-12-21", "2026-12-23", None, "2027-01-10"]
    assert items[0]["title"].startswith("Propose where the helper chats")
    assert items[1]["start"] and not items[1]["ongoing"]
    assert items[5]["ongoing"] and items[5]["due"] is None
    assert items[2]["tentative"] and not items[0]["tentative"]
    assert mom["date"] == "2026-12-16"
    assert mom["decisions"] == DECISIONS
    assert mom["open_points"] == OPEN
    assert mom["attendees"] == ["Mr Rao", "Asha", "Ravi", "Meena"]
    assert all("Engagement" not in i["title"] for i in items)     # a decision is not an action item


def test_table_with_pipes_is_read():
    check(mp.parse_mom(pipe_text()))


def test_an_old_flattened_table_is_still_read():
    check(mp.parse_mom(old_flat_text()))


def test_a_word_file_goes_from_upload_to_items():
    text = fp.extract_text_from_word(make_docx())
    assert "1 | Propose where the helper chats" in text
    assert text.index("Action items") < text.index("1 | Propose") < text.index("Open points")   # the document's own order
    check(mp.parse_mom(text))


def test_a_merged_cell_is_not_repeated():
    from docx import Document

    d = Document()
    t = d.add_table(rows=1, cols=3)
    t.cell(0, 0).merge(t.cell(0, 1)).text = "wide"
    t.cell(0, 2).text = "end"
    buf = io.BytesIO()
    d.save(buf)
    assert fp.extract_text_from_word(buf.getvalue()) == "wide | end"


def test_other_documents_are_left_alone():
    assert mp.parse_mom("Q3 revenue 12.5 lakh\n1 Sales 40\n2 Costs 22\nProfit 18") is None
    assert mp.parse_mom("Action items\nnothing here") is None
    assert not mp.looks_like_mom("")


def test_due_cells():
    ref = date(2026, 12, 16)
    assert mp.parse_due("17 Dec", ref)["due"] == "2026-12-17"
    assert mp.parse_due("5th Jan 2027", ref)["due"] == "2027-01-05"
    assert mp.parse_due("10 Jan", ref)["due"] == "2027-01-10"          # next January, not a past one
    assert mp.parse_due("2 Dec", ref)["due"] == "2026-12-02"           # a little in the past stays this year
    assert mp.parse_due("Ongoing", ref)["ongoing"]
    assert mp.parse_due("TBD", ref)["due"] is None
    assert mp.parse_due("31 Feb", ref) is None
    assert mp.parse_due("someday soon", ref) is None


def test_two_owners_and_names_with_titles():
    assert mp.split_owners("Asha + Ravi") == ["Asha", "Ravi"]
    assert mp.split_owners("Asha, Ravi and Meena") == ["Asha", "Ravi", "Meena"]
    assert mp.split_owners("Mr Rao") == ["Mr Rao"]


def test_a_title_ending_in_a_capital_word_keeps_its_owner_apart():
    mom = mp.parse_mom("MOM: x\nAction items\nOwner\nDue\n1 Finalise the setup document with Mr Rao Asha 21 Dec")
    assert mom["action_items"][0]["title"] == "Finalise the setup document with Mr Rao"
    assert mom["action_items"][0]["owners"] == ["Asha"]


def test_cards_are_one_per_item_for_the_bulk_creator():
    cards = mp.cards(mp.parse_mom(pipe_text()))
    assert len(cards) == 7
    by_title = {c["title"][:12]: c for c in cards}
    assert cards[1]["assignee_name"] == "Asha, Ravi" and cards[1]["due_date"] == "2026-12-21"
    assert "Starts" in cards[1]["description"]
    assert cards[5]["no_due"] and cards[5]["due_date"] is None and "Ongoing" in cards[5]["description"]
    assert "marked with *" in cards[2]["description"]
    assert all(c["from_mom"] for c in cards) and by_title


def test_prompt_block_lists_everything():
    block = mp.prompt_block(mp.parse_mom(pipe_text()))
    assert "7 action items" in block and "owner: Asha + Ravi; starts 21 Dec)" in block and "ongoing" in block


def test_a_long_meeting_keeps_every_item():
    rows = [f"{i} | Task number {i} | Asha | 17 Dec" for i in range(1, 61)]
    mom = mp.parse_mom("MOM: Big meeting\n16 Dec 2026\nAction items\n# | Action | Owner | Due\n" + "\n".join(rows))
    assert len(mom["action_items"]) == 60 and len(mp.cards(mom)) == 60
