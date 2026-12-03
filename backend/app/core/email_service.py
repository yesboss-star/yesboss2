import functools
import html as _html
import logging
import re
import smtplib
from collections.abc import Callable
from email.header import Header
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from .config import settings

logger = logging.getLogger("yesboss.email")

SMTP_HOST = getattr(settings, "SMTP_HOST", "")
SMTP_PORT = getattr(settings, "SMTP_PORT", 587)
SMTP_USER = getattr(settings, "SMTP_USER", "")
SMTP_PASS = getattr(settings, "SMTP_PASS", "")
SMTP_FROM = getattr(settings, "SMTP_FROM", "noreply@yesboss.app")


def is_email_configured() -> bool:
    return bool(SMTP_HOST and SMTP_USER and SMTP_PASS)


def send_email(to_email: str, subject: str, html_body: str, text_body: str | None = None, attachments: list[tuple[str, bytes, str]] | None = None) -> bool:
    if not is_email_configured():
        logger.warning("SMTP not configured - skipping email")
        return False

    logger.info("Preparing to send email to %s: %s", to_email, subject)
    try:
        if attachments:
            msg = MIMEMultipart("mixed")
            body = MIMEMultipart("alternative")
            body.attach(MIMEText(text_body or "", "plain"))
            body.attach(MIMEText(html_body, "html"))
            msg.attach(body)
            for filename, payload, mimetype in attachments:
                part = MIMEApplication(payload, _subtype=mimetype.split("/")[-1])
                part.add_header("Content-Disposition", "attachment", filename=filename)
                msg.attach(part)
        else:
            msg = MIMEMultipart("alternative")
            msg.attach(MIMEText(text_body or "", "plain"))
            msg.attach(MIMEText(html_body, "html"))
        msg["From"] = SMTP_FROM
        msg["To"] = to_email
        msg["Subject"] = Header(subject, "utf-8")  # type: ignore[assignment]

        logger.debug("Connecting to SMTP %s:%s", SMTP_HOST, SMTP_PORT)
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.set_debuglevel(1)
            server.starttls()
            logger.debug("Logging in as %s", SMTP_USER)
            server.login(SMTP_USER, SMTP_PASS)
            match = re.search(r'<([^>]+)>', SMTP_FROM)
            from_addr = match.group(1) if match else SMTP_FROM
            server.sendmail(from_addr, to_email, msg.as_string())

        logger.info(f"Email sent successfully to {to_email}: {subject}")
        return True
    except smtplib.SMTPAuthenticationError as e:
        logger.error("SMTP authentication failed for %s: %s. Check SMTP_USER/SMTP_PASS and ensure an app-specific password is used.", SMTP_USER, e)
        return False
    except smtplib.SMTPException as e:
        logger.error("SMTP error sending to %s: %s", to_email, e)
        return False
    except Exception as e:
        logger.error("Failed to send email to %s: %s", to_email, e, exc_info=True)
        return False


APP_NAME = "YESBOSS"

_TEMPLATE_HEADER = """<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="font-family:-apple-system,sans-serif;background:#f5f5f5;padding:32px">
  <table style="max-width:560px;margin:0 auto;background:white;border-radius:12px;overflow:hidden">
    <tr><td style="padding:24px 32px;background:linear-gradient(135deg,#6366f1,#8b5cf6)">
      <h1 style="color:white;margin:0;font-size:20px">{app_name}</h1>
    </td></tr>
    <tr><td style="padding:32px">"""

_TEMPLATE_FOOTER = """      <p style="margin-top:24px;font-size:12px;color:#999">This notification was sent by {app_name}.</p>
    </td></tr>
  </table>
</body>
</html>"""


def _escaped(render):
    """HTML-escape every string handed to an email template.

    Task titles, names and org names are user-controlled; interpolating them raw let anyone
    put markup / phishing links into mails sent to managers and owners.
    """
    @functools.wraps(render)
    def wrapper(*args, **kwargs):
        args = tuple(_html.escape(a) if isinstance(a, str) else a for a in args)
        kwargs = {k: (_html.escape(v) if isinstance(v, str) else v) for k, v in kwargs.items()}
        return render(*args, **kwargs)
    return wrapper


@_escaped
def _render_basic(title: str, message: str, link: str | None = None, action_label: str | None = None) -> str:
    body = f"""<h2 style="margin:0 0 8px;font-size:18px">{title}</h2>
      <p style="margin:0 0 16px;color:#555;line-height:1.5">{message}</p>"""
    if link:
        body += f"""<a href="{link}" style="display:inline-block;padding:10px 20px;background:#6366f1;color:white;text-decoration:none;border-radius:8px;font-size:14px">{action_label or "View Details"}</a>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


@_escaped
def _render_task_deadline_reminder(task_name: str, due_date: str, link: str | None = None) -> str:
    body = f"""<h2 style="margin:0 0 8px;font-size:18px;color:#1e293b">Task Due Soon</h2>
      <p style="margin:0 0 4px;color:#555;line-height:1.5">Your task <strong style="color:#6366f1">{task_name}</strong> is due on <strong>{due_date}</strong>.</p>
      <p style="margin:0 0 16px;color:#888;font-size:13px">Please ensure it's completed on time to keep the team on track.</p>"""
    if link:
        body += f"""<a href="{link}" style="display:inline-block;padding:10px 20px;background:#6366f1;color:white;text-decoration:none;border-radius:8px;font-size:14px">View Task</a>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


@_escaped
def _render_task_overdue(task_name: str, link: str | None = None) -> str:
    body = f"""<h2 style="margin:0 0 8px;font-size:18px;color:#dc2626">Task Overdue</h2>
      <p style="margin:0 0 4px;color:#555;line-height:1.5">Task <strong style="color:#dc2626">{task_name}</strong> is now overdue.</p>
      <p style="margin:0 0 16px;color:#888;font-size:13px">This task has passed its deadline. If unresolved, this will be escalated to the organization owner.</p>"""
    if link:
        body += f"""<a href="{link}" style="display:inline-block;padding:10px 20px;background:#dc2626;color:white;text-decoration:none;border-radius:8px;font-size:14px">View Task</a>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


@_escaped
def _render_escalation_owner(task_name: str, assignee: str, days_overdue: int, link: str | None = None) -> str:
    body = f"""<h2 style="margin:0 0 8px;font-size:18px;color:#dc2626">Escalation - Task Overdue</h2>
      <p style="margin:0 0 4px;color:#555;line-height:1.5">Task <strong style="color:#dc2626">{task_name}</strong> assigned to <strong>{assignee}</strong> is <strong>{days_overdue} day(s)</strong> overdue.</p>
      <p style="margin:0 0 16px;color:#888;font-size:13px">This task has been escalated to you as the organization owner. Please review and take necessary action.</p>"""
    if link:
        body += f"""<a href="{link}" style="display:inline-block;padding:10px 20px;background:#dc2626;color:white;text-decoration:none;border-radius:8px;font-size:14px">View Task</a>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


def _render_weekly_digest(items: list) -> str:
    items_html = ""
    for item in items[:20]:
        items_html += f"""<tr><td style="padding:8px 0;border-bottom:1px solid #eee">
          <strong style="font-size:14px">{_html.escape(str(item.get('title','')))}</strong>
          <p style="margin:4px 0 0;font-size:13px;color:#666">{_html.escape(str(item.get('message','')))}</p>
        </td></tr>"""
    body = f"""<h2 style="margin:0 0 16px;font-size:18px;color:#1e293b">Your Weekly Digest</h2>
      <p style="margin:0 0 12px;color:#555;font-size:13px">Here's a summary of your notifications this week.</p>
      <table style="width:100%;border-collapse:collapse">{items_html or '<p style="color:#999;font-size:13px">No new notifications.</p>'}</table>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


def _render_monthly_report(report_data: dict) -> str:
    completed = report_data.get("completed", 0)
    overdue = report_data.get("overdue", 0)
    rate = report_data.get("completion_rate", 0)
    feedback = report_data.get("feedback", "")
    body = f"""<h2 style="margin:0 0 8px;font-size:18px;color:#1e293b">Monthly Performance Report</h2>
      <table style="width:100%;border-collapse:collapse;margin-bottom:16px">
        <tr><td style="padding:8px;background:#f8fafc;border:1px solid #e2e8f0;font-size:14px;color:#555">Tasks Completed</td><td style="padding:8px;background:#f8fafc;border:1px solid #e2e8f0;font-size:14px;font-weight:bold">{completed}</td></tr>
        <tr><td style="padding:8px;border:1px solid #e2e8f0;font-size:14px;color:#555">Tasks Overdue</td><td style="padding:8px;border:1px solid #e2e8f0;font-size:14px;font-weight:bold">{overdue}</td></tr>
        <tr><td style="padding:8px;background:#f8fafc;border:1px solid #e2e8f0;font-size:14px;color:#555">Completion Rate</td><td style="padding:8px;background:#f8fafc;border:1px solid #e2e8f0;font-size:14px;font-weight:bold">{rate}%</td></tr>
      </table>
      <p style="margin:0 0 8px;color:#555;font-size:13px"><strong>AI Feedback:</strong> {_html.escape(str(feedback))}</p>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


@_escaped
def _render_otp_email(otp: str, purpose: str = "verification") -> str:
    if purpose == "password_reset":
        title = "Reset Your Password"
        message = "You requested a password reset. Use the code below to verify your identity and set a new password."
    else:
        title = "Verify Your Email"
        message = "Thanks for signing up! Use the code below to verify your email address."
    body = f"""<h2 style="margin:0 0 8px;font-size:18px;color:#1e293b">{title}</h2>
      <p style="margin:0 0 20px;color:#555;line-height:1.5">{message}</p>
      <div style="background:#f8fafc;border:2px dashed #6366f1;border-radius:12px;padding:24px;text-align:center;margin-bottom:20px">
        <p style="margin:0 0 8px;font-size:12px;color:#888;text-transform:uppercase;letter-spacing:1px">Your 6-digit code</p>
        <p style="margin:0;font-size:36px;font-weight:bold;letter-spacing:8px;color:#6366f1;font-family:monospace">{otp}</p>
      </div>
      <p style="margin:0 0 8px;color:#555;font-size:14px">This code expires in <strong>10 minutes</strong>.</p>
      <p style="margin:0;color:#888;font-size:13px">If you didn't request this, you can safely ignore this email.</p>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


@_escaped
def _render_owner_approval(requester_name: str, requester_email: str, org_name: str, approve_link: str, reject_link: str) -> str:
    body = f"""<h2 style="margin:0 0 8px;font-size:18px;color:#1e293b">Co-Owner Request</h2>
      <p style="margin:0 0 4px;color:#555;line-height:1.5"><strong style="color:#6366f1">{requester_name}</strong> ({requester_email}) has requested to join <strong>{org_name}</strong> as a co-owner.</p>
      <p style="margin:0 0 20px;color:#888;font-size:13px">Please review and approve or reject this request.</p>
      <div style="text-align:center;margin-bottom:16px">
        <a href="{approve_link}" style="display:inline-block;padding:12px 32px;background:#22c55e;color:white;text-decoration:none;border-radius:8px;font-size:15px;font-weight:600;margin-right:12px">Approve</a>
        <a href="{reject_link}" style="display:inline-block;padding:12px 32px;background:#ef4444;color:white;text-decoration:none;border-radius:8px;font-size:15px;font-weight:600">Reject</a>
      </div>
      <p style="margin:0;color:#999;font-size:12px">This link is unique and can only be used once.</p>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


@_escaped
def _render_owner_request_approved(org_name: str, requester_name: str) -> str:
    body = f"""<h2 style="margin:0 0 8px;font-size:18px;color:#1e293b">Request Approved</h2>
      <p style="margin:0 0 16px;color:#555;line-height:1.5">Hi {requester_name}, your request to join <strong>{org_name}</strong> as a co-owner has been approved.</p>
      <p style="margin:0 0 16px;color:#555;line-height:1.5">You can now sign in and access the organization dashboard.</p>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


@_escaped
def _render_owner_request_rejected(org_name: str, requester_name: str) -> str:
    body = f"""<h2 style="margin:0 0 8px;font-size:18px;color:#1e293b">Request Declined</h2>
      <p style="margin:0 0 16px;color:#555;line-height:1.5">Hi {requester_name}, your request to join <strong>{org_name}</strong> as a co-owner has been declined.</p>
      <p style="margin:0 0 16px;color:#555;line-height:1.5">Please contact the organization administrator for more information.</p>"""
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + _TEMPLATE_FOOTER.format(app_name=APP_NAME)


TEMPLATE_RENDERERS: dict[str, Callable[..., str]] = {
    "default": _render_basic,
    "otp": _render_otp_email,
    "task_deadline_reminder": _render_task_deadline_reminder,
    "task_overdue": _render_task_overdue,
    "escalation_owner": _render_escalation_owner,
    "weekly_digest": _render_weekly_digest,
    "monthly_report": _render_monthly_report,
    "owner_approval": _render_owner_approval,
    "owner_request_approved": _render_owner_request_approved,
    "owner_request_rejected": _render_owner_request_rejected,
}


def send_notification_email(to_email: str, title: str, message: str, link: str | None = None, action_label: str | None = None, template_name: str = "default", template_data: dict | None = None, attachments: list[tuple[str, bytes, str]] | None = None):
    if template_name and template_name in TEMPLATE_RENDERERS:
        renderer = TEMPLATE_RENDERERS[template_name]
        td = template_data or {}
        if template_name == "task_deadline_reminder":
            html = renderer(task_name=td.get("task_name", message), due_date=td.get("due_date", ""), link=link)
        elif template_name == "task_overdue":
            html = renderer(task_name=td.get("task_name", message), link=link)
        elif template_name == "escalation_owner":
            html = renderer(task_name=td.get("task_name", message), assignee=td.get("assignee", "Unknown"), days_overdue=td.get("days_overdue", 0), link=link)
        elif template_name == "weekly_digest":
            html = renderer(items=td.get("items", []))
        elif template_name == "monthly_report":
            html = renderer(report_data=td or {})
        elif template_name == "owner_approval":
            html = renderer(
                requester_name=td.get("requester_name", "Someone"),
                requester_email=td.get("requester_email", ""),
                org_name=td.get("org_name", "the organization"),
                approve_link=td.get("approve_link", ""),
                reject_link=td.get("reject_link", ""),
            )
        elif template_name == "owner_request_approved":
            html = renderer(
                org_name=td.get("org_name", "the organization"),
                requester_name=td.get("requester_name", "there"),
            )
        elif template_name == "owner_request_rejected":
            html = renderer(
                org_name=td.get("org_name", "the organization"),
                requester_name=td.get("requester_name", "there"),
            )
        else:
            html = TEMPLATE_RENDERERS["default"](title, message, link, action_label)
    else:
        html = TEMPLATE_RENDERERS["default"](title, message, link, action_label)
    send_email(to_email, f"{APP_NAME} - {title}", html, text_body=f"{title}\n\n{message}\n\n{link or ''}", attachments=attachments)


def _render_weekly_review(name: str, scope: str, sections: list[tuple[str, list[str]]], counts: dict,
                          app_link: str, unsubscribe_link: str) -> str:
    """Weekly review mail. Section lines carry names and task text, so every one is escaped here."""
    e = _html.escape
    headline = "Your company this week" if scope == "company" else "Your week"
    summary = " &middot; ".join(
        f"{counts[k]} {label}" for k, label in (("done", "done"), ("open", "open"), ("missed", "missed"), ("no_evidence", "unclear"))
        if counts.get(k))
    body = f"""<h2 style="margin:0 0 4px;font-size:18px;color:#1e293b">{e(headline)}</h2>
      <p style="margin:0 0 16px;color:#555">Hi {e(name)}, here is your weekly review.</p>
      <p style="margin:0 0 16px;color:#6366f1;font-size:14px">{summary}</p>"""
    for title, lines in sections:
        items = "".join(f'<li style="margin:0 0 6px;color:#334155;line-height:1.4">{e(line)}</li>' for line in lines)
        body += f'<h3 style="margin:16px 0 6px;font-size:15px;color:#1e293b">{e(title)}</h3><ul style="margin:0;padding-left:18px">{items}</ul>'
    body += (f'<p style="margin:24px 0 0"><a href="{e(app_link)}" style="display:inline-block;padding:10px 20px;background:#6366f1;'
             f'color:white;text-decoration:none;border-radius:8px;font-size:14px">Open the full review</a></p>')
    footer = _TEMPLATE_FOOTER.format(app_name=APP_NAME).replace(
        f"This notification was sent by {APP_NAME}.",
        f'You get this every Monday. <a href="{e(unsubscribe_link)}" style="color:#999">Stop these emails</a>.')
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + footer


def send_weekly_review_email(to_email: str, name: str, scope: str, sections: list[tuple[str, list[str]]], counts: dict,
                             app_link: str, unsubscribe_link: str) -> bool:
    html = _render_weekly_review(name, scope, sections, counts, app_link, unsubscribe_link)
    text = "\n\n".join([f"Hi {name}, here is your weekly review."] +
                       [f"{title}\n" + "\n".join(f"- {line}" for line in lines) for title, lines in sections] +
                       [f"Open the full review: {app_link}", f"Stop these emails: {unsubscribe_link}"])
    return send_email(to_email, f"{APP_NAME} - Your weekly review", html, text_body=text)


def send_otp_email(to_email: str, otp: str, purpose: str = "verification") -> bool:
    if purpose == "password_reset":
        subject = f"{APP_NAME} - Password Reset Code"
    else:
        subject = f"{APP_NAME} - Verify Your Email"
    html = _render_otp_email(otp, purpose)
    return send_email(to_email, subject, html, text_body=f"Your OTP code is: {otp}")


def send_digest_email(to_email: str, digest_items: list, frequency: str = "daily"):
    html = _render_weekly_digest(digest_items)
    send_email(to_email, f"{APP_NAME} - {frequency.capitalize()} Digest", html,
               text_body=f"{frequency.capitalize()} Digest\n\n" + "\n".join(
                   f"{i.get('title','')}: {i.get('message','')}" for i in digest_items[:20]))


def _render_org_invite(org_name: str, inviter: str, name: str, note: str, link: str) -> str:
    """The "join us on YesBoss" mail an owner sends to a teammate. Every value is escaped here."""
    e = _html.escape
    hello = f"Hi {e(name)}," if name else "Hi,"
    body = f"""<h2 style="margin:0 0 8px;font-size:18px;color:#1e293b">{e(inviter)} invited you to {e(org_name)} on {APP_NAME}</h2>
      <p style="margin:0 0 12px;color:#555;line-height:1.5">{hello}</p>
      <p style="margin:0 0 12px;color:#555;line-height:1.5">{e(inviter)} added you to the team on {APP_NAME}, the AI business OS where your tasks, goals and meetings live in one place.</p>"""
    if note:
        body += f'<p style="margin:0 0 12px;padding:10px 14px;background:#f1f5f9;border-radius:8px;color:#334155;line-height:1.5">{e(note)}</p>'
    body += f"""<ol style="margin:0 0 16px;padding-left:18px;color:#555;line-height:1.6">
        <li>Sign up with <strong>this email address</strong>, so we can match you to the team.</li>
        <li>Check your team details. The org chart (the team list) can also be uploaded in Settings.</li>
      </ol>
      <a href="{e(link)}" style="display:inline-block;padding:10px 20px;background:#6366f1;color:white;text-decoration:none;border-radius:8px;font-size:14px">Sign up on {APP_NAME}</a>"""
    footer = _TEMPLATE_FOOTER.format(app_name=APP_NAME).replace(
        f"This notification was sent by {APP_NAME}.",
        f"You got this because {e(inviter)} entered your email address. If this is not for you, you can ignore it.")
    return _TEMPLATE_HEADER.format(app_name=APP_NAME) + body + footer


def send_org_invite_email(to_email: str, org_name: str, inviter: str, name: str = "", note: str = "", link: str = "") -> bool:
    org_name = (org_name or "the team").strip()
    inviter = (inviter or "Your colleague").strip()
    note = (note or "").strip()[:500]
    html = _render_org_invite(org_name, inviter, (name or "").strip(), note, link)
    text = "\n\n".join(filter(None, [
        f"Hi {name}," if name else "Hi,",
        f"{inviter} invited you to {org_name} on {APP_NAME}, the AI business OS for tasks, goals and meetings.",
        note,
        f"1. Sign up with this email address: {link}",
        "2. Check your team details. The org chart (team list) can also be uploaded in Settings.",
    ]))
    return send_email(to_email, f"{inviter} invited you to {org_name} on {APP_NAME}", html, text_body=text)
