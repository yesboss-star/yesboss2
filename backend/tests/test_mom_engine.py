"""MoM engine tests. Every name, company and number below is invented: they copy the LAYOUTS of real
minutes (action tables, a tracker workbook, owner columns written as first names / titles / "Team" / a company),
never their content."""
import io
from datetime import date

import pytest

from app.core import mom_engine as mom

MEETING = date(2026, 12, 1)  # a Tuesday
TODAY = date(2026, 12, 9)

TEAM = [
    {"email": "asha@acme.test", "name": "Asha Rao", "title": "QA Lead"},
    {"email": "ravi@acme.test", "name": "Ravi Kumar", "title": "Sales Manager"},
    {"email": "ravi.s@acme.test", "name": "Ravi Shah", "title": "Engineer"},
    {"email": "mira@acme.test", "name": "Mira Joshi", "title": ""},
    {"email": "dev@acme.test", "name": "Dev Patel", "title": ""},
]


# ---------------------------------------------------------------- owners
def owner(text, attendees=()):
    return mom.resolve_owner(text, TEAM, set(attendees), org_names=["Acme Test"])


def test_a_first_name_is_sure():
    o = owner("Mira")
    assert o.status == "sure" and o.emails == ["mira@acme.test"]


def test_honorifics_are_ignored():
    assert owner("Dev Sir").emails == ["dev@acme.test"]
    assert owner("Mira Madam").emails == ["mira@acme.test"]
    assert owner("Mr. Dev Patel").emails == ["dev@acme.test"]


def test_two_names_give_two_owners():
    o = owner("Mira & Dev")
    assert o.status == "sure" and o.emails == ["mira@acme.test", "dev@acme.test"]


def test_a_shared_first_name_needs_a_pick_unless_attendance_settles_it():
    o = owner("Ravi")
    assert o.status == "pick" and {c["email"] for c in o.candidates} == {"ravi@acme.test", "ravi.s@acme.test"}
    settled = owner("Ravi", attendees={"ravi.s@acme.test"})
    assert settled.status == "sure" and settled.emails == ["ravi.s@acme.test"]


def test_an_address_in_brackets_next_to_a_name_is_exact():
    # the written name matches nobody on the chart, but the address is a team member's: that person owns it
    o = owner("Prisha K (mira@acme.test)")
    assert o.status == "sure" and o.emails == ["mira@acme.test"]
    # a shared first name is settled by the address, not by a pick
    both = owner("Ravi (ravi.s@acme.test)")
    assert both.status == "sure" and both.emails == ["ravi.s@acme.test"]
    # two people, each with an address
    two = owner("Mira (mira@acme.test) & Dev (dev@acme.test)")
    assert two.status == "sure" and two.emails == ["mira@acme.test", "dev@acme.test"]


def test_an_address_that_is_not_on_the_team_changes_nothing():
    o = owner("Mira (mira@elsewhere.test)")           # still matched by name, as before
    assert o.status == "sure" and o.emails == ["mira@acme.test"]
    unknown = owner("Test Vendor Contact (vendor@elsewhere.test)")
    assert unknown.status == "none" and unknown.emails == []


def test_the_company_owner_is_a_person_the_notes_can_name(offline_db):
    db = offline_db.db
    org_id = str(db.organizations.insert_one({"name": "Acme Test", "owner_id": "uid-owner", "co_owners": ["co@acme.test"]}).inserted_id)
    db.users.insert_one({"uid": "uid-owner", "email": "boss@acme.test", "full_name": "Bela Boss"})
    db.org_chart_members.insert_one({"organization_id": org_id, "email": "mira@acme.test", "full_name": "Mira Joshi", "role": "Analyst"})

    team = {m["email"]: m for m in mom.load_members(db, org_id)}
    assert team["boss@acme.test"]["name"] == "Bela Boss" and team["boss@acme.test"]["title"] == "Owner"
    assert "co@acme.test" in team                           # a co-owner written as an address is found too
    assert team["mira@acme.test"]["title"] == "Analyst"     # people already on the chart are not changed

    members = list(team.values())
    by_address = mom.resolve_owner("boss@acme.test", members, set())
    assert by_address.status == "sure" and by_address.emails == ["boss@acme.test"]
    by_name = mom.resolve_owner("Bela (boss@acme.test)", members, set())
    assert by_name.status == "sure" and by_name.emails == ["boss@acme.test"]


def test_an_owner_who_is_also_on_the_chart_is_listed_once(offline_db):
    db = offline_db.db
    org_id = str(db.organizations.insert_one({"name": "Acme Test", "owner_id": "boss@acme.test"}).inserted_id)
    db.org_chart_members.insert_one({"organization_id": org_id, "email": "boss@acme.test", "full_name": "Bela Boss", "role": "CEO"})
    boss = [m for m in mom.load_members(db, org_id) if m["email"] == "boss@acme.test"]
    assert len(boss) == 1 and boss[0]["title"] == "CEO"


def test_a_role_title_finds_the_person_who_holds_it():
    assert owner("QA Lead").emails == ["asha@acme.test"]


def test_a_title_with_a_slash_is_one_title():
    team = TEAM + [{"email": "n@acme.test", "name": "Nita Rao", "title": "AI/ML Engineer"},
                   {"email": "o@acme.test", "name": "Omar Ali", "title": "AI/ML Engineer"}]
    o = mom.resolve_owner("AI/ML Engineer", team, set())
    assert o.status == "pick" and {c["email"] for c in o.candidates} == {"n@acme.test", "o@acme.test"}


def test_a_team_is_never_a_person():
    o = owner("Both teams", attendees={"mira@acme.test", "dev@acme.test"})
    assert o.status == "none" and o.emails == []
    assert {c["email"] for c in o.candidates} == {"mira@acme.test", "dev@acme.test"}  # offered, not chosen


@pytest.mark.parametrize("text", ["", "To be confirmed", "TBC", "-", "N/A", "Pending"])
def test_placeholders_are_unowned(text):
    assert owner(text).status == "none"


def test_the_company_itself_is_not_an_owner():
    o = owner("Acme Test")
    assert o.status == "none" and "company" in o.reason.lower()


def test_a_customer_name_is_flagged_as_client_side():
    o = owner("Globex Industries")
    assert o.status == "none" and o.client_side


def test_a_team_member_with_the_customer_is_assigned_to_the_member_to_track():
    o = owner("Mira; customer to confirm")
    assert o.status == "sure" and o.emails == ["mira@acme.test"] and o.client_side


def test_an_unknown_name_is_never_guessed():
    o = owner("Zorblax")
    assert o.status == "none" and o.emails == []


def test_a_typo_is_offered_but_not_assigned():
    o = owner("Mirra")
    assert o.status == "pick" and [c["email"] for c in o.candidates] == ["mira@acme.test"]


# ---------------------------------------------------------------- deadlines
def dl(text, meeting=MEETING):
    return mom.resolve_deadline(text, meeting, TODAY)


def test_exact_dates():
    assert dl("04th Dec 2026").when == date(2026, 12, 4)
    assert dl("05-12-2026").when == date(2026, 12, 5)
    assert dl("2026-12-07").when == date(2026, 12, 7)


def test_a_weekday_is_the_next_one_after_the_meeting():
    assert dl("Friday").when == date(2026, 12, 4)
    assert dl("Tuesday").when == date(2026, 12, 8)  # same weekday means a week later


def test_this_week_and_this_month_count_from_the_meeting():
    assert dl("This week").when == date(2026, 12, 4)
    assert dl("This month").when == date(2026, 12, 31)


def test_a_month_name_means_the_end_of_that_month():
    assert dl("January").when == date(2027, 1, 31)
    assert dl("Dec 2026").when == date(2026, 12, 31)


def test_within_n_working_days_uses_the_later_end_of_a_range():
    assert dl("Within 3-4 working days").when == date(2026, 12, 7)  # Tue + 4 working days


def test_event_based_deadlines_have_no_made_up_date():
    d = dl("Before next demo")
    assert d.when is None and d.kind == "event" and "demo" in d.note.lower()


def test_blank_and_priority_words_are_no_deadline():
    assert dl("").kind == "none" and dl("TBC").kind == "none" and dl("High priority").kind == "none"


def test_asap_has_no_date_but_is_remembered():
    d = dl("ASAP")
    assert d.when is None and "soon as possible" in d.note


def test_priority_is_found_even_in_the_timeline_column():
    assert mom.read_priority("", "High priority") == "high"
    assert mom.read_priority("Low") == "low"
    assert mom.read_priority("", "Friday") == "medium"


# ---------------------------------------------------------------- headings
@pytest.mark.parametrize("heading,role", [
    ("Action Item", "action"), ("Actions", "action"), ("Next Steps", "action"), ("Task", "action"),
    ("Owner", "owner"), ("Assigned Owner", "owner"), ("Responsible", "owner"), ("Lead", "owner"),
    ("Timeline", "due"), ("Due Date", "due"), ("Target Date", "due"), ("Deadline", "due"),
    ("Status", "status"), ("Priority", "priority"), ("Opportunity / Client", "context"),
    ("Sr. No.", "id"), ("#", "id"), ("Meeting Date", "meeting"),
])
def test_headings_are_understood(heading, role):
    assert mom.header_role(heading) == role


# ---------------------------------------------------------------- documents
def _docx(build):
    from docx import Document

    document = Document()
    build(document)
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def _table(document, rows):
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    return table


def _word_mom():
    def build(d):
        d.add_paragraph("Weekly Review Meeting – Acme Test")
        _table(d, [["Meeting Date", "01-Dec-2026"], ["Attendees", "Acme Test: Mira Joshi, Dev Patel; Globex: Hank Smith"]])
        d.add_paragraph("1. Discussion")
        d.add_paragraph("Long talk about the plant that is not an action.")
        d.add_paragraph("2. Action Plan")
        _table(d, [
            ["Sr. No.", "Action Item", "Owner", "Timeline", "Status"],
            ["1", "Share the revised quotation", "Mira", "Friday", "Open"],
            ["2", "Prepare the training plan", "Both teams", "This week", "Open"],
            ["3", "Collect sample data from the line", "Globex Industries", "Within 3 working days", "Open"],
            ["4", "Old item already shipped", "Dev", "01-Nov-2026", "Completed"],
            ["5", "Demo environment ready", "Dev Sir", "Before next demo", "In progress"],
        ])
    return _docx(build)


def test_a_word_action_table_is_read_by_its_headings():
    doc = mom.read_mom(_word_mom(), "mom.docx")
    assert doc.meeting_date == date(2026, 12, 1)
    assert "Mira Joshi" in doc.attendees and "Dev Patel" in doc.attendees
    rows = mom.action_rows(doc)
    assert [r.title for r in rows] == [
        "Share the revised quotation", "Prepare the training plan", "Collect sample data from the line",
        "Old item already shipped", "Demo environment ready"]
    assert rows[0].owner_text == "Mira" and rows[0].due_text == "Friday"


def test_the_whole_pipeline_on_a_word_mom():
    doc = mom.read_mom(_word_mom(), "mom.docx")
    built = mom.build_items(mom.action_rows(doc), doc, TEAM, org_names=["Acme Test"], today=TODAY)
    by_title = {i["title"]: i for i in built["items"]}
    assert "Old item already shipped" not in by_title            # completed rows are skipped
    assert built["skipped_done"][0]["title"] == "Old item already shipped"

    quote = by_title["Share the revised quotation"]
    assert quote["owner_status"] == "sure" and quote["assignee_emails"] == ["mira@acme.test"]
    assert quote["due_date"].startswith("2026-12-04")

    team = by_title["Prepare the training plan"]
    assert team["owner_status"] == "needs_owner" and team["assignee_emails"] == []
    assert {s["email"] for s in team["assignee_suggestions"]} == {"mira@acme.test", "dev@acme.test"}

    client = by_title["Collect sample data from the line"]
    assert client["owner_status"] == "needs_owner" and client["client_side"]
    assert client["due_date"].startswith("2026-12-04")           # 3 working days after Tue 1 Dec

    demo = by_title["Demo environment ready"]
    assert demo["owner_status"] == "sure" and demo["assignee_emails"] == ["dev@acme.test"]
    assert demo["due_date"] is None and "demo" in demo["due_note"].lower()


def test_the_date_can_come_from_the_file_name():
    doc = mom.read_mom(b"", "MOM_Globex_30_11_2026.docx", text="Notes\nsomething")
    assert doc.meeting_date == date(2026, 11, 30)


def test_a_workbook_tracker_with_other_headings_and_sections():
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "MoM"
    ws.append(["Weekly Sales Review"])
    ws.append(["Meeting Date:", "07-12-2026"])
    ws.append([])
    ws.append(["2. NEXT ACTIONS"])
    ws.append(["#", "Opportunity", "Action", "Lead", "Target", "Priority"])
    ws.append([1, "Initech", "Send the proposal", "Ravi", "Friday", "High"])
    ws.append([2, "Hooli", "Book a site visit", "Mira / Dev", "This month", "Medium"])
    ws.append([3, "Hooli", "Review pricing", "To be confirmed", "", "Low"])
    stream = io.BytesIO()
    wb.save(stream)

    doc = mom.read_mom(stream.getvalue(), "tracker.xlsx")
    assert doc.meeting_date == date(2026, 12, 7)
    built = mom.build_items(mom.action_rows(doc), doc, TEAM, today=TODAY)
    items = {i["title"]: i for i in built["items"]}
    assert items["Initech – Send the proposal"]["priority"] == "high"
    assert items["Initech – Send the proposal"]["owner_status"] == "pick"       # two Ravis, nobody says which
    assert items["Hooli – Book a site visit"]["assignee_emails"] == ["mira@acme.test", "dev@acme.test"]
    assert items["Hooli – Book a site visit"]["due_date"].startswith("2026-12-31")
    assert items["Hooli – Review pricing"]["owner_status"] == "needs_owner"
    assert items["Hooli – Review pricing"]["priority"] == "low"


def test_pasted_text_with_a_pipe_table():
    text = ("Meeting Date: 02-12-2026\n| Action | Owner | Due |\n|---|---|---|\n"
            "| Send invoice | Dev | 05-12-2026 |\n")
    doc = mom.read_mom(None, "", text)
    built = mom.build_items(mom.action_rows(doc), doc, TEAM, today=TODAY)
    assert built["items"][0]["assignee_emails"] == ["dev@acme.test"]
    assert built["items"][0]["due_date"].startswith("2026-12-05")


def test_a_table_with_no_action_column_gives_no_tasks():
    text = "| Topic | Decision |\n|---|---|\n| Budget | Approved |\n"
    assert mom.action_rows(mom.read_mom(None, "", text)) == []


def test_ai_rows_keep_the_owner_as_written_and_are_resolved_by_the_engine():
    rows = mom.merge_ai_rows([{"title": "Call the vendor", "owner_text": "Mira", "due_text": "Friday"},
                              {"title": "", "owner_text": "x"}, "junk"])
    doc = mom.MomDoc(meeting_date=MEETING)
    built = mom.build_items(rows, doc, TEAM, today=TODAY)
    assert len(built["items"]) == 1
    assert built["items"][0]["assignee_emails"] == ["mira@acme.test"] and built["items"][0]["due_date"].startswith("2026-12-04")


def test_a_long_document_is_not_cut_off():
    rows = "".join(f"| Task number {i} | Dev | 10-12-2026 |\n" for i in range(120))
    doc = mom.read_mom(None, "", "| Action | Owner | Due |\n|---|---|---|\n" + rows)
    assert len(mom.action_rows(doc)) == 120


# ---------------------------------------------------------------- the entry point (fake database, fake AI)
class _Coll:
    def __init__(self, rows):
        self.rows = rows

    def find(self, *_a, **_k):
        return iter(self.rows)

    def find_one(self, *_a, **_k):
        return None


class _Db:
    def __init__(self):
        self.org_chart_members = _Coll([{"email": m["email"], "full_name": m["name"], "title": m["title"]} for m in TEAM])
        self.employees = _Coll([])
        self.organizations = _Coll([])

    def __getitem__(self, name):
        return getattr(self, name)


async def test_a_table_mom_never_needs_the_ai():
    calls = []

    async def ask(prompt, system):
        calls.append(prompt)
        return "[]"

    built = await mom.analyse(_Db(), "org1", data=_word_mom(), filename="mom.docx", text="", title="Weekly", ask_ai=ask)
    assert calls == [] and built["structured"] and not built["ai_used"]
    assert len(built["items"]) == 4


async def test_free_text_notes_go_to_the_ai_and_owners_are_still_resolved_by_the_engine():
    async def ask(prompt, system):
        assert "do not choose" in system.lower()
        return '[{"title": "Call the vendor", "owner_text": "Mira Madam", "due_text": "Friday"}, {"title": "Fix the gate", "owner_text": "Both teams"}]'

    built = await mom.analyse(_Db(), "org1", data=None, filename="notes.txt",
                              text="Meeting Date: 01-12-2026\nWe talked. Mira will call the vendor.", ask_ai=ask)
    first, second = built["items"]
    assert first["assignee_emails"] == ["mira@acme.test"] and first["due_date"].startswith("2026-12-04")
    assert second["owner_status"] == "needs_owner"


async def test_a_long_note_is_read_in_pieces_not_cut_off():
    seen = []

    async def ask(prompt, system):
        seen.append(len(prompt))
        return "[]"

    text = "\n".join(f"Line {i} " + "word " * 30 for i in range(400))      # far more than 8000 characters
    await mom.analyse(_Db(), "org1", data=None, filename="n.txt", text=text, ask_ai=ask)
    assert len(seen) > 1


async def test_an_item_that_is_already_an_open_task_for_the_same_owner_is_flagged():
    db = _Db()

    class Tasks(_Coll):
        def find(self, *_a, **_k):
            class Cur(list):
                def limit(self, _n):
                    return self
            return Cur(self.rows)

    db.tasks = Tasks([{"title": "Share the revised quotation", "assignee_email": "mira@acme.test", "assignee_id": ["mira@acme.test"]}])
    built = await mom.analyse(db, "org1", data=_word_mom(), filename="mom.docx", text="", title="Weekly")
    flagged = {i["title"]: i.get("duplicate_of") for i in built["items"]}
    assert flagged["Share the revised quotation"] == "Share the revised quotation"
    assert flagged["Demo environment ready"] is None


# ---------------------------------------------------------------- another company's people are not our team
CUSTOMER_TEAM = TEAM + [{"email": "ketan@acme.test", "name": "Ketan", "title": ""}]


def _customer_doc():
    text = ("Meeting Date: 01-12-2026" + chr(10) + "Attendees: Acme Test: Mira Joshi, Dev Patel; Zed Corp: Ketan Rao, Lina Shah" + chr(10)
            + "| Action | Owner | Due |" + chr(10) + "|---|---|---|" + chr(10)
            + "| Send drawings | Ketan Rao | Friday |" + chr(10)
            + "| Share quote | Mira | Friday |" + chr(10) + "| Pick a vendor | Zed Corp | Friday |" + chr(10))
    return mom.read_mom(None, "", text)


def test_attendees_listed_under_another_company_are_never_matched_to_the_team():
    doc = _customer_doc()
    built = mom.build_items(mom.action_rows(doc), doc, CUSTOMER_TEAM, org_names=["Acme Test"], today=TODAY)
    assert "ketan@acme.test" not in built["attendees"]
    by = {i["title"]: i for i in built["items"]}
    drawings = by["Send drawings"]
    assert drawings["assignee_emails"] == [] and drawings["client_side"]          # the customer's Ketan is not our Ketan
    assert "ketan@acme.test" not in {s["email"] for s in by["Pick a vendor"]["assignee_suggestions"]}
    assert by["Share quote"]["assignee_emails"] == ["mira@acme.test"]


def test_a_company_word_marks_the_other_side_even_when_our_company_is_not_listed():
    text = "Attendees: Zed Corp: Ketan Rao" + chr(10) + "| Action | Owner |" + chr(10) + "|---|---|" + chr(10) + "| Send drawings | Ketan |" + chr(10)
    doc = mom.read_mom(None, "", text)
    built = mom.build_items(mom.action_rows(doc), doc, CUSTOMER_TEAM, org_names=["Acme Test"], today=TODAY)
    assert built["items"][0]["assignee_emails"] == []


def test_a_parenthesised_company_after_a_name_marks_that_person_as_outside():
    text = ("Attendees: Mira Joshi, Ketan Rao (Zed Corp)" + chr(10) + "| Action | Owner |" + chr(10) + "|---|---|" + chr(10)
            + "| Send drawings | Ketan |" + chr(10))
    doc = mom.read_mom(None, "", text)
    assert doc.attendee_orgs == {"Ketan Rao": "Zed Corp"}
    built = mom.build_items(mom.action_rows(doc), doc, CUSTOMER_TEAM, org_names=["Acme Test"], today=TODAY)
    assert built["items"][0]["assignee_emails"] == []


def test_a_person_is_not_outside_just_because_a_title_is_in_brackets():
    pairs = mom._split_names("Mira Joshi (QA Lead), Dev Patel")
    assert pairs == [("Mira Joshi", ""), ("Dev Patel", "")]


# ---------------------------------------------------------------- a customer who shares a name with one of ours
def _built(text, org="Acme Test"):
    doc = mom.read_mom(None, "", text)
    return mom.build_items(mom.action_rows(doc), doc, TEAM, org_names=[org], today=TODAY)["items"]


NL = chr(10)
HEAD = "| Action | Owner | Due |" + NL + "|---|---|---|" + NL


def test_a_name_written_with_the_customer_company_is_the_customers_and_our_point_of_contact_tracks_it():
    text = ("Customer: Zed Corp" + NL + "Acme Test POC: Dev" + NL + HEAD + "| Send the drawings | Mira (Zed Corp) | Friday |" + NL)
    item = _built(text)[0]
    assert item["assignee_emails"] == ["dev@acme.test"] and item["client_side"] and item["owner_status"] == "sure"
    assert "point of contact" in item["owner_reason"]


def test_the_customers_full_name_is_not_our_member_with_the_same_first_name():
    text = ("Attendees: Acme Test: Mira Joshi, Dev Patel; Zed Corp: Mira Rao" + NL + "Acme Test POC: Dev" + NL
            + HEAD + "| Approve the quote | Mira Rao | Friday |" + NL + "| Share the plan | Mira Joshi | Friday |" + NL)
    approve, share = _built(text)
    assert approve["assignee_emails"] == ["dev@acme.test"] and approve["client_side"]
    assert share["assignee_emails"] == ["mira@acme.test"] and not share["client_side"]


def test_a_bare_shared_first_name_is_asked_not_guessed():
    text = ("Attendees: Acme Test: Mira Joshi, Dev Patel; Zed Corp: Mira Rao" + NL + HEAD + "| Confirm the visit | Mira | Friday |" + NL)
    item = _built(text)[0]
    assert item["owner_status"] == "pick" and item["assignee_emails"] == []
    assert [c["email"] for c in item["assignee_suggestions"]] == ["mira@acme.test"]
    assert "customer" in item["owner_reason"].lower()


def test_the_item_itself_can_name_who_follows_up_with_the_customer():
    text = ("Attendees: Acme Test: Mira Joshi, Dev Patel; Zed Corp: Mira Rao" + NL
            + "| Action | Owner | Due |" + NL + "|---|---|---|" + NL
            + "| Send the test report. Dev to follow up | Mira Rao | Friday |" + NL
            + "| Send the invoice. Mira Joshi to follow up | Mira Rao | Friday |" + NL
            + "| Send the notes. Mira to follow up | Mira Rao | Friday |" + NL)
    dev, mira_full, bare = _built(text)
    assert dev["assignee_emails"] == ["dev@acme.test"] and "named in the item" in dev["owner_reason"]
    assert mira_full["assignee_emails"] == ["mira@acme.test"]            # written in full: ours
    assert bare["assignee_emails"] == []                                 # a bare "Mira" could be the customer's


def test_the_customers_own_contact_line_is_not_ours():
    text = ("Customer: Zed Corp" + NL + "Zed Corp POC: Dev" + NL + HEAD + "| Send the drawings | Zed Corp | Friday |" + NL)
    item = _built(text)[0]
    assert item["assignee_emails"] == [] and item["client_side"]


def test_a_customer_item_with_nobody_to_track_it_asks():
    item = _built("Customer: Zed Corp" + NL + HEAD + "| Send the drawings | Mira (Zed Corp) | Friday |" + NL)[0]
    assert item["owner_status"] == "needs_owner" and item["client_side"]


async def test_an_ai_re_read_of_a_table_row_is_not_added_twice():
    text = ("Meeting Date: 01-12-2026" + NL + "| Action | Owner | Due |" + NL + "|---|---|---|" + NL
            + "| Share the test report with the customer Mira to follow up | Mira | Friday |" + NL + NL
            + "Next Action Plan" + NL + "- Share the test report with the customer. Mira to follow up" + NL)

    async def ask(prompt, system):
        return '[{"title": "Share the test report with the customer", "owner_text": "Mira to follow up"}]'

    built = await mom.analyse(_Db(), "org1", data=None, filename="n.txt", text=text, ask_ai=ask)
    assert [i["title"] for i in built["items"]] == ["Share the test report with the customer Mira to follow up"]


async def test_the_same_action_for_two_workstreams_stays_two_tasks_but_an_identical_row_is_one():
    head = "| Action | Workstream | Owner | Due |" + NL + "|---|---|---|---|" + NL
    text = ("Meeting Date: 01-12-2026" + NL + head
            + "| Proceed with go-live | Plant A | Mira | Friday |" + NL
            + "| Proceed with go-live | Plant B | Mira | Friday |" + NL
            + "| Proceed with go-live | Plant B | Mira | Friday |" + NL)
    built = await mom.analyse(_Db(), "org1", data=None, filename="n.txt", text=text, ask_ai=None)
    assert len(built["items"]) == 2
