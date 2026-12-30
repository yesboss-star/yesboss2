import io
import logging
from datetime import datetime
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..core.database import get_database
from ..core.personal import NOT_PERSONAL
from ..dependencies.auth import get_current_user_optional
from ..dependencies.scope import assert_org_owner, is_org_member, is_org_owner

router = APIRouter()
logger = logging.getLogger("yesboss.reports")

def get_user_org_id(user) -> str | None:
    if hasattr(user, 'user_metadata') and user.user_metadata:
        return user.user_metadata.get("organization_id")
    return None


async def _is_org_owner(db, org_id: str, user_id: str) -> bool:
    """Check if user_id is the primary owner of the org."""
    from bson import ObjectId
    org = db.organizations.find_one(
        {"_id": ObjectId(org_id) if ObjectId.is_valid(org_id) else org_id},
        {"owner_id": 1}
    )
    if not org:
        return False
    return org.get("owner_id") == user_id


class ReportRequest(BaseModel):
    period: str = "weekly"
    sections: list[str] | None = None
    organization_id: str | None = None
    employee_email: str | None = None
    use_template: bool = False

def build_report_content(db, org_id: str, request: ReportRequest) -> dict[str, Any]:
    # a company report never includes what an employee keeps to themselves ("only for me")
    goals = list(db.goals.find({"organization_id": org_id, **NOT_PERSONAL}).sort("created_at", -1))
    tasks = list(db.tasks.find({"organization_id": org_id, **NOT_PERSONAL}).sort("created_at", -1))
    members = list(db.org_chart_members.find({"organization_id": org_id}))

    total_goals = len(goals)
    active_goals = len([g for g in goals if g.get("status") == "active"])
    completed_goals = len([g for g in goals if g.get("status") == "completed"])

    total_tasks = len(tasks)
    completed_tasks = len([t for t in tasks if t.get("status") in ("completed", "approved")])
    pending_tasks = len([t for t in tasks if t.get("status") == "pending"])
    in_progress_tasks = len([t for t in tasks if t.get("status") == "in_progress"])

    departments = {}
    for g in goals:
        dept = g.get("department") or "general"
        if dept not in departments:
            departments[dept] = {"goals": 0, "tasks": 0}
        departments[dept]["goals"] += 1
    for t in tasks:
        dept = t.get("department") or "general"
        if dept not in departments:
            departments[dept] = {"goals": 0, "tasks": 0}
        departments[dept]["tasks"] += 1

    now = datetime.utcnow()
    employee_insights = []
    for m in members:
        email = m.get("email", "")
        name = m.get("full_name", email)
        emp_tasks = [t for t in tasks if t.get("assignee_email") == email or email in (t.get("assignee_id") or [])]
        emp_completed = len([t for t in emp_tasks if t.get("status") in ("completed", "approved")])
        emp_pending = len([t for t in emp_tasks if t.get("status") == "pending"])
        emp_in_progress = len([t for t in emp_tasks if t.get("status") == "in_progress"])
        emp_overdue = len([t for t in emp_tasks if t.get("due_date") and t.get("status") not in ("completed", "approved") and _is_overdue_from(t.get("due_date"), now)])
        stuck_tasks = [t for t in emp_tasks if t.get("blocked") or (t.get("status") == "pending" and t.get("created_at") and (now - _parse_dt(t["created_at"])).days > 7)]
        # facts only: a count, never a verdict about the person
        suggestion = ""
        if emp_overdue > 0:
            suggestion = f"{emp_overdue} overdue task(s)"
        elif emp_pending > 3:
            suggestion = f"{emp_pending} pending tasks"
        employee_insights.append({
            "name": name,
            "email": email,
            "department": m.get("department", ""),
            "completed": emp_completed,
            "pending": emp_pending,
            "in_progress": emp_in_progress,
            "overdue": emp_overdue,
            "stuck": len(stuck_tasks),
            "suggestion": suggestion,
        })

    task_breakdown = []
    for t in tasks[:20]:
        ae = t.get("assignee_email")
        if isinstance(ae, (list, tuple)):
            ae = ae[0] if ae else None
        an = t.get("assignee_name")
        if isinstance(an, (list, tuple)):
            an = ", ".join(str(x) for x in an) if an else None
        assignee = ae or an or "Unassigned"
        if isinstance(assignee, (list, tuple)):
            assignee = ", ".join(str(x) for x in assignee) if assignee else "Unassigned"
        assignee = str(assignee)
        created = t.get("created_at")
        days_open = (now - _parse_dt(created)).days if created else 0
        task_breakdown.append({
            "title": t.get("title", "Untitled")[:60],
            "status": t.get("status", "unknown"),
            "assignee": assignee,
            "priority": t.get("priority", "medium"),
            "days_open": days_open,
        })

    return {
        "generated_at": now.isoformat(),
        "period": request.period,
        "summary": {
            "total_goals": total_goals,
            "active_goals": active_goals,
            "completed_goals": completed_goals,
            "total_tasks": total_tasks,
            "completed_tasks": completed_tasks,
            "pending_tasks": pending_tasks,
            "in_progress_tasks": in_progress_tasks,
            "team_size": len(members),
            "completion_rate": round((completed_tasks / total_tasks * 100) if total_tasks > 0 else 0, 1),
        },
        "departments": departments,
        "goals": [{"title": g.get("title"), "status": g.get("status"), "priority": g.get("priority"), "department": g.get("department")} for g in goals[:10]],
        "tasks": [{"title": t.get("title"), "status": t.get("status"), "priority": t.get("priority")} for t in tasks[:10]],
        "employee_insights": employee_insights,
        "task_breakdown": task_breakdown,
    }


def _parse_dt(val):
    if isinstance(val, datetime):
        return val
    if isinstance(val, str):
        try:
            return datetime.fromisoformat(val.replace("Z", ""))
        except Exception:
            return datetime.utcnow()
    return datetime.utcnow()


def _is_overdue_from(due_date, now):
    if not due_date:
        return False
    try:
        d = _parse_dt(due_date)
        return d < now
    except Exception:
        return False

def generate_pdf(content: dict[str, Any], org_name: str = "YesBoss") -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        rightMargin=54, leftMargin=54,
        topMargin=54, bottomMargin=54
    )
    styles = getSampleStyleSheet()

    primary = colors.HexColor('#0ea5e9')
    dark = colors.HexColor('#1e293b')
    muted = colors.HexColor('#64748b')
    border = colors.HexColor('#e2e8f0')
    light_bg = colors.HexColor('#f8fafc')

    title_style = ParagraphStyle('Title2', parent=styles['Title'], fontSize=26, spaceAfter=4, textColor=dark, leading=32)
    subtitle_style = ParagraphStyle('Sub', parent=styles['Normal'], fontSize=10, spaceAfter=20, textColor=muted, leading=14)
    section_style = ParagraphStyle('Section', parent=styles['Heading2'], fontSize=15, spaceAfter=8, spaceBefore=18, textColor=primary, leading=20)
    body_style = ParagraphStyle('Body', parent=styles['Normal'], fontSize=9.5, spaceAfter=6, leading=14, textColor=dark)
    cell_style = ParagraphStyle('Cell', parent=styles['Normal'], fontSize=8.5, leading=11, textColor=dark)
    footer_style = ParagraphStyle('Footer', parent=styles['Normal'], fontSize=8, spaceBefore=20, textColor=muted, alignment=1)

    story = []

    story.append(Paragraph(org_name, title_style))
    story.append(Paragraph(f"Weekly Performance Report &mdash; {content.get('period', 'weekly').capitalize()}", subtitle_style))
    story.append(Paragraph(f"Generated: {content['generated_at'][:10]}", subtitle_style))
    story.append(Spacer(1, 6))
    story.append(Paragraph("<hr/>", body_style))
    story.append(Spacer(1, 6))

    # the owner's pulse opens the report (present only when an owner is the one reading it)
    from ..core.report_generator import owner_list_flowables, pulse_flowables, watch_flowables

    owner_styles = {
        "section": section_style,
        "name": ParagraphStyle('WatchName', parent=styles['Heading3'], fontSize=11, textColor=dark, spaceBefore=6, spaceAfter=3),
        "body": body_style,
        "muted": ParagraphStyle('WatchMuted', parent=body_style, fontSize=8, textColor=muted),
    }
    story.extend(pulse_flowables(content.get("pulse"), owner_styles))

    summary = content["summary"]

    story.append(Paragraph("Executive Summary", section_style))
    metrics_table = [
        ["Metric", "Value"],
        ["Active Goals", str(summary["active_goals"])],
        ["Completed Goals", str(summary["completed_goals"])],
        ["Total Tasks", str(summary["total_tasks"])],
        ["Completed Tasks", str(summary["completed_tasks"])],
        ["Pending Tasks", str(summary["pending_tasks"])],
        ["In Progress", str(summary["in_progress_tasks"])],
        ["Team Size", str(summary["team_size"])],
        ["Completion Rate", f"{summary['completion_rate']}%"],
    ]
    tbl = Table(metrics_table, colWidths=[3.2*inch, 2.2*inch])
    tbl.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), primary),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('FONTNAME', (0, 1), (0, -1), 'Helvetica'),
        ('LEFTPADDING', (0, 0), (-1, -1), 12),
        ('RIGHTPADDING', (0, 0), (-1, -1), 12),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 0.5, border),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, light_bg]),
    ]))
    story.append(tbl)
    story.append(Spacer(1, 6))

    status_text = f"Overall completion rate is <b>{summary['completion_rate']}%</b> ({summary['completed_tasks']} of {summary['total_tasks']} tasks)."
    story.append(Paragraph(status_text, body_style))
    story.append(Spacer(1, 12))

    # who needs the owner's attention (present only when an owner is the one reading the report)
    story.extend(watch_flowables(content.get("performance_watch"), owner_styles))
    story.extend(owner_list_flowables(content.get("pulse"), owner_styles))

    goals = content.get("goals", [])
    if goals:
        story.append(Paragraph("Goals Overview", section_style))
        goal_header = [Paragraph("<b>Title</b>", cell_style), Paragraph("<b>Status</b>", cell_style), Paragraph("<b>Priority</b>", cell_style), Paragraph("<b>Department</b>", cell_style)]
        goal_rows = [goal_header]
        for g in goals:
            goal_rows.append([
                Paragraph(str(g.get("title") or "-")[:55], cell_style),
                Paragraph(str(g.get("status") or "-"), cell_style),
                Paragraph(str(g.get("priority") or "-"), cell_style),
                Paragraph(str(g.get("department") or "-"), cell_style),
            ])
        tbl = Table(goal_rows, colWidths=[3*inch, 0.9*inch, 0.8*inch, 1*inch])
        tbl.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), primary),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('GRID', (0, 0), (-1, -1), 0.5, border),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, light_bg]),
        ]))
        story.append(tbl)
        story.append(Spacer(1, 12))

    tasks = content.get("tasks", [])
    if tasks:
        story.append(Paragraph("Recent Tasks", section_style))
        task_header = [Paragraph("<b>Title</b>", cell_style), Paragraph("<b>Status</b>", cell_style), Paragraph("<b>Priority</b>", cell_style)]
        task_rows = [task_header]
        for t in tasks:
            task_rows.append([
                Paragraph(str(t.get("title") or "-")[:55], cell_style),
                Paragraph(str(t.get("status") or "-"), cell_style),
                Paragraph(str(t.get("priority") or "-"), cell_style),
            ])
        tbl = Table(task_rows, colWidths=[3.8*inch, 1*inch, 1*inch])
        tbl.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), primary),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('GRID', (0, 0), (-1, -1), 0.5, border),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, light_bg]),
        ]))
        story.append(tbl)
        story.append(Spacer(1, 12))

    departments = content.get("departments", {})
    if departments:
        story.append(Paragraph("Department Breakdown", section_style))
        dept_header = [Paragraph("<b>Department</b>", cell_style), Paragraph("<b>Goals</b>", cell_style), Paragraph("<b>Tasks</b>", cell_style)]
        dept_rows = [dept_header]
        for dept, info in departments.items():
            dept_rows.append([
                Paragraph(dept.capitalize(), cell_style),
                Paragraph(str(info.get("goals", 0)), cell_style),
                Paragraph(str(info.get("tasks", 0)), cell_style),
            ])
        tbl = Table(dept_rows, colWidths=[2.5*inch, 1.5*inch, 1.5*inch])
        tbl.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), primary),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
            ('TOPPADDING', (0, 0), (-1, -1), 7),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
            ('GRID', (0, 0), (-1, -1), 0.5, border),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, light_bg]),
        ]))
        story.append(tbl)

    task_breakdown = content.get("task_breakdown", [])
    if task_breakdown:
        story.append(Paragraph("Task Status by Assignee", section_style))
        tb_header = [Paragraph("<b>Task</b>", cell_style), Paragraph("<b>Status</b>", cell_style), Paragraph("<b>Assignee</b>", cell_style), Paragraph("<b>Priority</b>", cell_style), Paragraph("<b>Days</b>", cell_style)]
        tb_rows = [tb_header]
        for t in task_breakdown:
            assignee_val = t.get("assignee", "-")
            if isinstance(assignee_val, (list, tuple)):
                assignee_val = ", ".join(str(x) for x in assignee_val) if assignee_val else "-"
            else:
                assignee_val = str(assignee_val) if assignee_val is not None else "-"
            tb_rows.append([
                Paragraph(str(t.get("title") or "-"), cell_style),
                Paragraph(str(t.get("status") or "-"), cell_style),
                Paragraph(assignee_val[:30], cell_style),
                Paragraph(str(t.get("priority") or "-"), cell_style),
                Paragraph(str(t.get("days_open", 0)), cell_style),
            ])
        tbl = Table(tb_rows, colWidths=[2.4*inch, 0.8*inch, 1.2*inch, 0.7*inch, 0.5*inch])
        tbl.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), primary),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTSIZE', (0, 0), (-1, -1), 7.5),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('GRID', (0, 0), (-1, -1), 0.5, border),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, light_bg]),
        ]))
        story.append(tbl)
        story.append(Spacer(1, 12))

    employee_insights = content.get("employee_insights", [])
    if employee_insights:
        story.append(Paragraph("Employee Insights", section_style))
        ei_header = [Paragraph("<b>Employee</b>", cell_style), Paragraph("<b>Done</b>", cell_style), Paragraph("<b>Pending</b>", cell_style), Paragraph("<b>Overdue</b>", cell_style), Paragraph("<b>Stuck</b>", cell_style), Paragraph("<b>Suggestion</b>", cell_style)]
        ei_rows = [ei_header]
        for e in employee_insights:
            ei_rows.append([
                Paragraph(e.get("name", "-")[:20], cell_style),
                Paragraph(str(e.get("completed", 0)), cell_style),
                Paragraph(str(e.get("pending", 0)), cell_style),
                Paragraph(str(e.get("overdue", 0)), cell_style),
                Paragraph(str(e.get("stuck", 0)), cell_style),
                Paragraph(e.get("suggestion", "-")[:40], cell_style),
            ])
        tbl = Table(ei_rows, colWidths=[1.2*inch, 0.5*inch, 0.6*inch, 0.6*inch, 0.5*inch, 2.2*inch])
        tbl.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), primary),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTSIZE', (0, 0), (-1, -1), 7.5),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('GRID', (0, 0), (-1, -1), 0.5, border),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, light_bg]),
        ]))
        story.append(tbl)
        story.append(Spacer(1, 12))

        overdue_emps = [e for e in employee_insights if e.get("overdue", 0) > 0]
        stuck_emps = [e for e in employee_insights if e.get("stuck", 0) > 0]
        action_lines = []
        for e in overdue_emps:
            action_lines.append(f"<b>{e['name']}</b> has {e['overdue']} overdue task(s) — schedule a review")
        for e in stuck_emps:
            action_lines.append(f"<b>{e['name']}</b> has {e['stuck']} stuck task(s) — assign a mentor or unblock")
        if action_lines:
            story.append(Paragraph("Recommended Actions", section_style))
            for line in action_lines:
                story.append(Paragraph(f"&bull; {line}", body_style))
            story.append(Spacer(1, 12))

    story.append(Spacer(1, 30))
    story.append(Paragraph("<hr/>", body_style))
    story.append(Paragraph("This report was generated automatically by YesBoss AI Business Operating System.", footer_style))

    doc.build(story)
    buf.seek(0)
    return buf.getvalue()

@router.post("/generate")
async def generate_report(
    request: ReportRequest,
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = request.organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    # Org-wide business reports are visible to any org member.
    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    goals_count = db.goals.count_documents({"organization_id": org_id, **NOT_PERSONAL})
    tasks_count = db.tasks.count_documents({"organization_id": org_id, **NOT_PERSONAL})

    if goals_count == 0 and tasks_count == 0:
        raise HTTPException(
            status_code=400,
            detail="Insufficient data to generate report. Add goals and tasks first."
        )

    content = build_report_content(db, org_id, request)

    org = db.organizations.find_one({"_id": ObjectId(org_id) if ObjectId.is_valid(org_id) else org_id})
    org_name = org.get("name", "YesBoss") if org else "YesBoss"

    report_doc: dict[str, Any] = {
        "organization_id": org_id,
        "period": request.period,
        "content": content,
        "template_used": False,
        "created_at": datetime.utcnow(),
        "created_by": getattr(current_user, 'id', None),
    }

    if request.use_template:
        template = db.files.find_one({"organization_id": org_id, "category": "report_template"})
        if template:
            from ..core.report_template import fill_template
            template_bytes = template.get("content") or template.get("file_data")
            if template_bytes:
                fill_data = {"org_name": org_name, "summary": content["summary"], "content": content}
                try:
                    filled_docx = fill_template(template_bytes, fill_data)
                    report_doc["template_docx"] = filled_docx
                    report_doc["template_used"] = True
                except Exception as e:
                    logger.warning(f"Template fill failed, falling back to default: {e}")

    # Who needs attention is for the owner's eyes only. Any member may download a report, so it is kept apart from the
    # shared content and added back only when an owner downloads it.
    watch = pulse = None
    if await is_org_owner(db, org_id, current_user):
        from ..core.performance_watch import performance_watch
        from ..core.weekly_pulse import build_pulse, save_values

        watch = performance_watch(db, org_id)
        pulse = build_pulse(db, org_id, watch=watch)
        save_values(db, org_id, datetime.utcnow(), pulse)    # so next week can show how each number moved
        report_doc["owner_only"] = {"performance_watch": watch, "pulse": pulse}

    result = db.reports.insert_one(report_doc)
    report_doc["_id"] = str(result.inserted_id)

    return {
        "report": {
            "id": report_doc["_id"],
            "period": request.period,
            "generated_at": content["generated_at"],
            **({"performance_watch": watch} if watch else {}),
            **({"pulse": pulse} if pulse else {}),
            "summary": content["summary"],
            "departments": content["departments"],
            "goals": content.get("goals", []),
            "tasks": content.get("tasks", []),
            "task_breakdown": content.get("task_breakdown", []),
            "employee_insights": content.get("employee_insights", []),
            "template_used": report_doc.get("template_used", False),
        }
    }

@router.get("/performance-watch")
async def get_performance_watch(
    organization_id: str = Query(...),
    current_user = Depends(get_current_user_optional)
):
    """The "needs attention this week" section of the weekly report, live. Owner only: it names people."""
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    await assert_org_owner(db, organization_id, current_user)

    from ..core.performance_watch import performance_watch

    return {"watch": performance_watch(db, organization_id)}


@router.get("/pulse")
async def get_pulse(
    organization_id: str = Query(...),
    current_user = Depends(get_current_user_optional)
):
    """"This week at a glance", live: cash runway, money owed, sales, goals at risk, people. Owner only: it holds the
    company's finances and names people. Reading it saves nothing."""
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")
    await assert_org_owner(db, organization_id, current_user)

    from ..core.weekly_pulse import build_pulse

    return {"pulse": build_pulse(db, organization_id)}


@router.get("/history")
async def list_reports(
    organization_id: str | None = None,
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    query = {"organization_id": org_id}
    if current_user and getattr(current_user, 'id', None):
        query["created_by"] = current_user.id

    reports = list(db.reports.find(query).sort("created_at", -1).limit(20))
    for r in reports:
        r["_id"] = str(r["_id"])
        if "content" in r and isinstance(r["content"], dict):
            r["summary"] = r["content"].get("summary", {})
        r["template_used"] = r.get("template_used", False)
        r.pop("template_docx", None)
        r.pop("owner_only", None)
    return {"reports": reports}

@router.post("/generate/employee")
async def generate_employee_report_endpoint(
    request: ReportRequest,
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = request.organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    my_email = (getattr(current_user, 'email', None) or '').strip()
    asked = (request.employee_email or '').strip()
    if await is_org_owner(db, org_id, current_user):
        # An owner may ask for anyone in the company; with no name given the report is about the owner.
        employee_email = asked or my_email
    else:
        # Everyone else may only generate a report about themselves.
        if asked and asked.lower() != my_email.lower():
            raise HTTPException(status_code=403, detail="Access denied")
        employee_email = my_email
    if not employee_email:
        raise HTTPException(status_code=400, detail="Could not determine the employee for this report")

    from ..core.report_generator import generate_employee_report

    report = await generate_employee_report(db, org_id, employee_email, request.period)
    return {"report": report}


@router.post("/generate/all-employees")
async def generate_all_employee_reports(
    request: ReportRequest,
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = request.organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    # Per-employee reports across the whole org are owner-only.
    if not await is_org_owner(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    from ..core.report_generator import generate_employee_report

    members = list(db.org_chart_members.find({"organization_id": org_id}))
    if not members:
        raise HTTPException(status_code=400, detail="No employees found in organization")

    reports = []
    for m in members:
        email = m.get("email", "")
        if email:
            try:
                r = await generate_employee_report(db, org_id, email, request.period)
                reports.append(r)
            except Exception as e:
                logger.warning(f"Failed to generate report for {email}: {e}")

    return {"reports": reports, "total": len(reports)}


def generate_docx(content: dict[str, Any], org_name: str = "YesBoss") -> bytes:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    doc = Document()

    style = doc.styles['Normal']
    font = style.font
    font.name = 'Calibri'
    font.size = Pt(10)

    title = doc.add_heading(org_name, level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    period_str = content.get('period', 'weekly').capitalize()
    doc.add_paragraph(f"Weekly Performance Report — {period_str}").alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph(f"Generated: {content['generated_at'][:10]}").alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("")

    doc.add_heading("Executive Summary", level=1)
    summary = content["summary"]

    table = doc.add_table(rows=1, cols=2)
    table.style = 'Light Shading Accent 1'
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    hdr = table.rows[0].cells
    hdr[0].text = 'Metric'
    hdr[1].text = 'Value'

    metrics_rows = [
        ("Active Goals", str(summary["active_goals"])),
        ("Completed Goals", str(summary["completed_goals"])),
        ("Total Tasks", str(summary["total_tasks"])),
        ("Completed Tasks", str(summary["completed_tasks"])),
        ("Pending Tasks", str(summary["pending_tasks"])),
        ("In Progress", str(summary["in_progress_tasks"])),
        ("Team Size", str(summary["team_size"])),
        ("Completion Rate", f"{summary['completion_rate']}%"),
    ]
    for metric, value in metrics_rows:
        row = table.add_row().cells
        row[0].text = metric
        row[1].text = value

    doc.add_paragraph("")
    status_text = f"Overall completion rate is {summary['completion_rate']}% ({summary['completed_tasks']} of {summary['total_tasks']} tasks)."
    doc.add_paragraph(status_text)

    goals = content.get("goals", [])
    if goals:
        doc.add_heading("Goals Overview", level=1)
        table = doc.add_table(rows=1, cols=4)
        table.style = 'Light Shading Accent 1'
        hdr = table.rows[0].cells
        hdr[0].text = 'Title'
        hdr[1].text = 'Status'
        hdr[2].text = 'Priority'
        hdr[3].text = 'Department'
        for g in goals:
            row = table.add_row().cells
            row[0].text = g.get("title", "-")[:55]
            row[1].text = g.get("status", "-")
            row[2].text = g.get("priority", "-")
            row[3].text = g.get("department", "-")

    tasks = content.get("tasks", [])
    if tasks:
        doc.add_heading("Recent Tasks", level=1)
        table = doc.add_table(rows=1, cols=3)
        table.style = 'Light Shading Accent 1'
        hdr = table.rows[0].cells
        hdr[0].text = 'Title'
        hdr[1].text = 'Status'
        hdr[2].text = 'Priority'
        for t in tasks:
            row = table.add_row().cells
            row[0].text = t.get("title", "-")[:55]
            row[1].text = t.get("status", "-")
            row[2].text = t.get("priority", "-")

    departments = content.get("departments", {})
    if departments:
        doc.add_heading("Department Breakdown", level=1)
        table = doc.add_table(rows=1, cols=3)
        table.style = 'Light Shading Accent 1'
        hdr = table.rows[0].cells
        hdr[0].text = 'Department'
        hdr[1].text = 'Goals'
        hdr[2].text = 'Tasks'
        for dept, info in departments.items():
            row = table.add_row().cells
            row[0].text = dept.capitalize()
            row[1].text = str(info.get("goals", 0))
            row[2].text = str(info.get("tasks", 0))

    doc.add_paragraph("")
    doc.add_paragraph("This report was generated automatically by YesBoss AI Business Operating System.")

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.getvalue()


@router.get("/placeholders")
async def list_placeholders_endpoint():
    from ..core.report_template import list_placeholders
    return {"placeholders": list_placeholders()}


@router.post("/template/upload")
async def upload_template_file(
    organization_id: str = Query(...),
    file: UploadFile = File(...),
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    # The company's report template is shared by everyone, so only an owner may replace or remove it.
    await assert_org_owner(db, organization_id, current_user, "Only the owner can change the report template")

    if not file.filename or not file.filename.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail="Only .docx files are accepted")

    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 10MB)")

    from ..core.report_template import list_placeholders
    placeholders = list_placeholders()

    existing = db.files.find_one({"organization_id": organization_id, "category": "report_template"})
    if existing:
        db.files.update_one(
            {"_id": existing["_id"]},
            {"$set": {
                "filename": file.filename,
                "content": content,
                "file_type": "docx",
                "category": "report_template",
                "updated_at": datetime.utcnow(),
            }}
        )
        template_id = str(existing["_id"])
    else:
        result = db.files.insert_one({
            "organization_id": organization_id,
            "filename": file.filename,
            "content": content,
            "file_type": "docx",
            "category": "report_template",
            "created_at": datetime.utcnow(),
            "updated_at": datetime.utcnow(),
        })
        template_id = str(result.inserted_id)

    return {
        "success": True,
        "template": {
            "id": template_id,
            "filename": file.filename,
            "upload_date": datetime.utcnow().isoformat(),
            "placeholder_count": len(placeholders),
        }
    }


@router.get("/template")
async def get_template(
    organization_id: str = Query(...),
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    template = db.files.find_one(
        {"organization_id": organization_id, "category": "report_template"},
        {"content": 0}
    )
    if not template:
        return {"template": None}

    from ..core.report_template import list_placeholders
    return {
        "template": {
            "id": str(template["_id"]),
            "filename": template.get("filename", ""),
            "upload_date": template.get("created_at", datetime.utcnow()).isoformat() if isinstance(template.get("created_at"), datetime) else str(template.get("created_at", "")),
            "placeholder_count": len(list_placeholders()),
        }
    }


@router.delete("/template")
async def delete_template(
    organization_id: str = Query(...),
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    await assert_org_owner(db, organization_id, current_user, "Only the owner can change the report template")

    result = db.files.delete_one({"organization_id": organization_id, "category": "report_template"})
    return {"success": result.deleted_count > 0}


@router.get("/download/{report_id}")
async def download_report(
    report_id: str,
    format: str = Query("pdf", pattern="^(pdf|docx)$"),
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    report = db.reports.find_one({"_id": ObjectId(report_id)})
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")

    org_id = report.get("organization_id")
    # Reports are org-internal; require membership to download.
    if not await is_org_member(db, org_id, current_user):
        raise HTTPException(status_code=403, detail="Access denied")

    content = report.get("content", {})
    if report.get("owner_only") and await is_org_owner(db, org_id, current_user):
        content = {**content, **report["owner_only"]}   # the owner's part is added back for an owner only
    org = db.organizations.find_one({"_id": org_id}) if org_id else None
    org_name = org.get("name", "YesBoss") if org else "YesBoss"

    from fastapi.responses import Response

    if format == "docx":
        if report.get("template_used") and report.get("template_docx"):
            docx_bytes = report["template_docx"]
            suffix = "_template.docx"
        else:
            docx_bytes = generate_docx(content, org_name)
            suffix = ".docx"
        return Response(
            content=docx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={
                "Content-Disposition": f"attachment; filename=yesboss_report_{report_id}{suffix}",
                "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            }
        )

    try:
        pdf_bytes = generate_pdf(content, org_name)
    except Exception as e:
        logger.error(f"PDF generation failed for report {report_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"PDF generation failed: {e}")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=yesboss_report_{report_id}.pdf",
            "Content-Type": "application/pdf",
        }
    )
