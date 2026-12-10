"""Deadline-reminder email logic.

Sends a reminder email 2 days and 1 day before:
  - a RoundGrade's grading window closes (to lecturers with pending grades)
  - a Meeting's report window closes (to students who haven't submitted)
  - a report Submission's window closes (to students who haven't submitted)
  - a presentation Submission's window closes (to students who haven't submitted)

It also emails each company supervisor (mentor) of a cooperative education
student a student-specific rubric link once the round's grading window is
open (retrying daily after a failed send).

Designed to be run once a day (e.g. via cron calling
scripts/send_deadline_reminders.py). Idempotent: each (target, recipient,
days_before) combination is recorded in DeadlineNotification so re-running
the job the same day never sends duplicate emails.

Each daily run also deletes DeadlineNotification (email audit log) records
older than EMAIL_AUDIT_LOG_RETENTION_DAYS (1 year), so the audit log doesn't
grow forever.
"""

import datetime
import logging
import asyncio

import mongoengine as me

from bussaya import models
from bussaya.utils.mailer import Mailer
from bussaya.utils import mentor_grading

logger = logging.getLogger(__name__)

REMINDER_DAYS_BEFORE = [2, 1]
EMAIL_AUDIT_LOG_RETENTION_DAYS = 365


class Server:
    def __init__(self, settings):
        self.settings = settings
        self.mailer = Mailer(settings)
        self.base_url = settings.get("SITE_BASE_URL", "").rstrip("/")

        models.init_mongoengine(settings)
        self.running = False

    def start(self):
        asyncio.run(self.run())

    async def run(self):
        self.running = True
        while self.running:
            logger.info("Sleeping until next run time...")
            await self._sleep_until_next_run_time()
            try:
                logger.info("Running deadline reminders...")
                await self.run_deadline_reminders(self.settings)
            except Exception:
                logger.exception("Deadline reminders run failed")

            try:
                logger.info("Cleaning up old email audit logs...")
                removed_count = await self.cleanup_email_audit_logs()
                logger.info(
                    "Removed %s email audit log(s) older than %s days",
                    removed_count,
                    EMAIL_AUDIT_LOG_RETENTION_DAYS,
                )
            except Exception:
                logger.exception("Email audit log cleanup failed")

    def _get_ref(self, document, field_name):
        """Dereference a ReferenceField, returning None if the referenced
        document was deleted (dangling reference) instead of raising."""
        try:
            return getattr(document, field_name)
        except me.DoesNotExist:
            logger.warning(
                "%s %s has a dangling reference in '%s'; skipping",
                type(document).__name__,
                document.id,
                field_name,
            )
            return None

    async def _sleep_until_next_run_time(self, hour=3, minute=0):
        now = datetime.datetime.now()
        next_run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if next_run <= now:
            next_run += datetime.timedelta(days=1)
        await asyncio.sleep((next_run - now).total_seconds())

    async def _days_until(self, target_date):
        return (target_date.date() - datetime.date.today()).days

    async def _already_notified(self, target_type, target_id, recipient, days_before):
        return models.DeadlineNotification.objects(
            target_type=target_type,
            target_id=target_id,
            recipient=recipient,
            days_before=days_before,
        ).first()

    async def _record_notification(
        self,
        target_type,
        target_id,
        recipient,
        days_before,
        status,
        subject=None,
        error=None,
    ):
        models.DeadlineNotification(
            target_type=target_type,
            target_id=target_id,
            recipient=recipient,
            days_before=days_before,
            status=status,
            subject=subject,
            error=error,
        ).save()

    async def _send_reminder(
        self, target_type, target_id, recipient, days_before, subject, body
    ):
        if await self._already_notified(target_type, target_id, recipient, days_before):
            return "skipped"

        logger.info(
            f"Sending reminder to {recipient.email} for {target_type} {target_id} ({days_before} days before)"
        )
        sent, error = self.mailer.send(recipient.email, subject, body)
        await self._record_notification(
            target_type,
            target_id,
            recipient,
            days_before,
            "sent" if sent else "failed",
            subject=subject,
            error=error,
        )
        return "sent" if sent else "failed"

    async def send_round_grade_reminders(self):
        """Email lecturers who still have pending (result == '-') grades in a
        RoundGrade whose grading window closes in 2 or 1 day(s)."""

        counts = {"sent": 0, "failed": 0, "skipped": 0}
        template = models.EmailTemplate.get_or_create_default("round_grade_reminder")

        round_grades = models.RoundGrade.objects(
            release_status__ne="released", ended_date__gte=datetime.datetime.now()
        )
        for round_grade in round_grades:
            days_before = await self._days_until(round_grade.ended_date)
            if days_before not in REMINDER_DAYS_BEFORE:
                continue

            class_ = self._get_ref(round_grade, "class_")
            if not class_:
                continue

            pending = models.StudentGrade.objects(round_grade=round_grade, result="-")

            pending_counts_by_lecturer = {}
            for student_grade in pending:
                grader = self._get_ref(student_grade, "grader")
                lecturer = self._get_ref(grader, "lecturer") if grader else None
                if not lecturer:
                    continue
                pending_counts_by_lecturer[lecturer.id] = (
                    pending_counts_by_lecturer.get(lecturer.id, 0) + 1
                )

            for lecturer_id, pending_count in pending_counts_by_lecturer.items():
                lecturer = models.User.objects(id=lecturer_id).first()
                if not lecturer:
                    continue

                link = (
                    f"{self.base_url}/round_grades/{round_grade.id}/grading"
                    if self.base_url
                    else ""
                )
                subject, body = template.render(
                    lecturer_name=lecturer.fullname,
                    class_name=class_.name,
                    round_display=round_grade.get_type_display(),
                    deadline=round_grade.natural_ended_date(),
                    days_before=days_before,
                    pending_count=pending_count,
                    link=link,
                )

                result = await self._send_reminder(
                    "round_grade", round_grade.id, lecturer, days_before, subject, body
                )
                counts[result] += 1

        return counts

    async def send_meeting_report_reminders(self):
        """Email students in a class who haven't submitted their meeting report
        yet for a Meeting whose window closes in 2 or 1 day(s)."""

        counts = {"sent": 0, "failed": 0, "skipped": 0}
        template = models.EmailTemplate.get_or_create_default("meeting_reminder")
        meetings = models.Meeting.objects(ended_date__gte=datetime.datetime.now())

        for meeting in meetings:
            days_before = await self._days_until(meeting.ended_date)
            if days_before not in REMINDER_DAYS_BEFORE:
                continue

            class_ = self._get_ref(meeting, "class_")
            if not class_:
                continue

            for student in class_.get_students():
                if meeting.get_meeting_report_by_owner(student):
                    continue

                link = f"{self.base_url}/classes/{class_.id}" if self.base_url else ""
                subject, body = template.render(
                    student_name=student.fullname,
                    class_name=class_.name,
                    round_display=meeting.get_round_display(),
                    deadline=meeting.natural_ended_date(),
                    days_before=days_before,
                    link=link,
                )

                result = await self._send_reminder(
                    "meeting", meeting.id, student, days_before, subject, body
                )
                counts[result] += 1

        return counts

    async def _send_submission_reminders(self, submission_type):
        counts = {"sent": 0, "failed": 0, "skipped": 0}
        template = models.EmailTemplate.get_or_create_default(
            f"{submission_type}_reminder"
        )

        submissions = models.Submission.objects(
            type=submission_type, ended_date__gte=datetime.datetime.now()
        )
        for submission in submissions:
            days_before = await self._days_until(submission.ended_date)
            if days_before not in REMINDER_DAYS_BEFORE:
                continue

            class_ = self._get_ref(submission, "class_")
            if not class_:
                continue

            for student in class_.get_students():
                if submission.get_progress_report_by_owner(student):
                    continue

                link = f"{self.base_url}/classes/{class_.id}" if self.base_url else ""
                subject, body = template.render(
                    student_name=student.fullname,
                    class_name=class_.name,
                    round_display=submission.get_round_display(),
                    deadline=submission.natural_ended_date(),
                    days_before=days_before,
                    link=link,
                )

                result = await self._send_reminder(
                    submission_type, submission.id, student, days_before, subject, body
                )
                counts[result] += 1

        return counts

    async def send_report_reminders(self):
        return await self._send_submission_reminders("report")

    async def send_presentation_reminders(self):
        return await self._send_submission_reminders("presentation")

    async def send_mentor_rubric_requests(self):
        """Email the rubric link to the company supervisor of every ungraded
        mentor StudentGrade in an open cooperative-education RoundGrade.
        Each link is sent once; a failed send is retried on the next run."""

        counts = {"sent": 0, "failed": 0, "skipped": 0}
        now = datetime.datetime.now()

        round_grades = models.RoundGrade.objects(
            release_status__ne="released",
            started_date__lte=now,
            ended_date__gte=now,
        )
        for round_grade in round_grades:
            class_ = self._get_ref(round_grade, "class_")
            if (
                not class_
                or class_.type not in models.mentor_gradings.MENTOR_GRADING_CLASS_TYPES
            ):
                continue

            student_grades = models.StudentGrade.objects(
                round_grade=round_grade, grader__mentor__ne=None, grader__lecturer=None
            )
            for student_grade in student_grades:
                if student_grade.result != "-":
                    counts["skipped"] += 1
                    continue

                grader = self._get_ref(student_grade, "grader")
                if not grader or not self._get_ref(grader, "mentor"):
                    continue
                if not self._get_ref(student_grade, "student"):
                    continue

                invitation = models.MentorGradingInvitation.get_or_create_active(
                    student_grade
                )
                if invitation.status == "sent":
                    counts["skipped"] += 1
                    continue

                logger.info(
                    "Sending rubric request to mentor %s for student grade %s",
                    invitation.mentor.email,
                    student_grade.id,
                )
                sent, _ = mentor_grading.send_invitation(
                    invitation,
                    self.mailer,
                    mentor_grading.build_link(self.base_url, invitation.token),
                )
                counts["sent" if sent else "failed"] += 1

        return counts

    async def cleanup_email_audit_logs(self):
        """Delete DeadlineNotification records older than
        EMAIL_AUDIT_LOG_RETENTION_DAYS, so the email audit log doesn't grow
        forever."""

        cutoff = datetime.datetime.now() - datetime.timedelta(
            days=EMAIL_AUDIT_LOG_RETENTION_DAYS
        )
        old_logs = models.DeadlineNotification.objects(sent_date__lt=cutoff)
        count = old_logs.count()
        old_logs.delete()
        return count

    async def run_deadline_reminders(self, settings):
        mailer = Mailer(settings)
        base_url = settings.get("SITE_BASE_URL", "").rstrip("/")

        senders = {
            "round_grade": self.send_round_grade_reminders,
            "meeting": self.send_meeting_report_reminders,
            "report": self.send_report_reminders,
            "presentation": self.send_presentation_reminders,
            "mentor_rubric": self.send_mentor_rubric_requests,
        }

        summary = {}
        for target_type, sender in senders.items():
            try:
                summary[target_type] = await sender()
            except Exception:
                logger.exception("Deadline reminders for %s failed", target_type)
                summary[target_type] = {"sent": 0, "failed": 0, "skipped": 0}

        for target_type, counts in summary.items():
            logger.info(
                "Deadline reminders for %s: sent=%s failed=%s skipped=%s",
                target_type,
                counts["sent"],
                counts["failed"],
                counts["skipped"],
            )

        return summary
