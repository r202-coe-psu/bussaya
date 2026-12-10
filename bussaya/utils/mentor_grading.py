"""Sending the emailed rubric link to a company supervisor (mentor). Shared
by the daily controller job and the admin "new link" action."""

import datetime
import mongoengine as me

from bussaya import models


def build_link(base_url, token):
    base_url = (base_url or "").rstrip("/")
    return f"{base_url}/mentor-grading/{token}" if base_url else ""


def _safe(getter, default=None):
    try:
        return getter()
    except (me.DoesNotExist, AttributeError):
        return default


def render_invitation_email(invitation, link):
    student_grade = invitation.student_grade
    student = student_grade.student
    round_grade = invitation.round_grade
    mentor = invitation.mentor

    student_name_th = " ".join(
        part for part in [student.first_name_th, student.last_name_th] if part
    )

    template = models.EmailTemplate.get_or_create_default("mentor_rubric_request")
    return template.render(
        mentor_name=mentor.name,
        student_name=student.fullname,
        student_name_th=student_name_th,
        student_id=student.username,
        organization_name=_safe(lambda: mentor.organization.name, ""),
        class_name=_safe(lambda: round_grade.class_.name, ""),
        round_display=round_grade.get_type_display(),
        deadline=round_grade.natural_ended_date(),
        link=link,
    )


def send_invitation(invitation, mailer, link):
    """Email invitation's link to its mentor, update the invitation's send
    status and write an email audit log entry. Returns (sent, error)."""

    mentor = invitation.mentor
    subject = None

    if not link:
        sent, error = False, "SITE_BASE_URL is not configured, cannot build link"
    else:
        subject, body = render_invitation_email(invitation, link)
        sent, error = mailer.send(mentor.email, subject, body)

    now = datetime.datetime.now()
    invitation.status = "sent" if sent else "failed"
    invitation.last_error = error
    if sent:
        invitation.sent_date = now
    invitation.save()

    days_before = (invitation.round_grade.ended_date.date() - now.date()).days
    log_fields = dict(
        recipient_email=mentor.email or "",
        recipient_name=mentor.name,
        status="sent" if sent else "failed",
        sent_date=now,
        subject=subject,
        error=error,
    )
    # The audit log is unique per (target, recipient, days_before); a second
    # send for the same link on the same day updates that day's entry.
    existing = models.DeadlineNotification.objects(
        target_type="mentor_rubric",
        target_id=invitation.id,
        recipient=None,
        days_before=days_before,
    ).first()
    if existing:
        existing.update(**{f"set__{k}": v for k, v in log_fields.items()})
    else:
        models.DeadlineNotification(
            target_type="mentor_rubric",
            target_id=invitation.id,
            days_before=days_before,
            **log_fields,
        ).save()

    return sent, error
