"""Emailed rubric links for company supervisors (mentors) in cooperative
education classes.

A mentor is not a login account, so each mentor StudentGrade gets a
MentorGradingInvitation holding a random, student-specific token. The mentor
opens /mentor-grading/<token> from the email and fills in the rubric. The
link works until the round's grading window ends, or until an admin issues a
new link (which revokes the old one).
"""

import datetime
import secrets

import mongoengine as me

MENTOR_GRADING_CLASS_TYPES = ["cooperative"]

INVITATION_STATUS = [
    ("pending", "Not sent yet"),
    ("sent", "Sent"),
    ("failed", "Send failed"),
    ("revoked", "Revoked"),
]


def generate_token():
    return secrets.token_urlsafe(32)


class MentorGradingInvitation(me.Document):
    meta = {
        "collection": "mentor_grading_invitations",
        "indexes": ["token", "student_grade", "round_grade"],
    }

    token = me.StringField(required=True, unique=True, default=generate_token)

    student_grade = me.ReferenceField("StudentGrade", dbref=True, required=True)
    round_grade = me.ReferenceField("RoundGrade", dbref=True, required=True)
    mentor = me.ReferenceField("Mentor", dbref=True, required=True)

    status = me.StringField(required=True, default="pending", choices=INVITATION_STATUS)
    sent_date = me.DateTimeField()
    last_error = me.StringField()

    opened_date = me.DateTimeField()
    submitted_date = me.DateTimeField()

    created_date = me.DateTimeField(required=True, default=datetime.datetime.now)

    def is_revoked(self):
        return self.status == "revoked"

    def is_mentor_current(self):
        """False once an admin assigned a different mentor to the student."""
        try:
            grader = self.student_grade.grader
            return bool(grader and grader.mentor and grader.mentor.id == self.mentor.id)
        except me.DoesNotExist:
            return False

    def get_closed_reason(self, now=None):
        """None if the link can be used to grade right now, otherwise a short
        reason shown to the supervisor."""
        now = now or datetime.datetime.now()

        if self.is_revoked() or not self.is_mentor_current():
            return (
                "ลิงก์นี้ไม่สามารถใช้งานได้แล้ว กรุณาใช้ลิงก์ล่าสุดที่ได้รับทางอีเมล / "
                "This link is no longer valid. Please use the most recent link sent to you."
            )

        round_grade = self.round_grade
        if round_grade.release_status == "released":
            return (
                "ผลการประเมินรอบนี้ประกาศแล้ว / "
                "Grades for this round have already been released."
            )
        if now < round_grade.started_date:
            return (
                "ยังไม่ถึงช่วงเวลาการประเมิน / The grading period has not started yet."
            )
        if now > round_grade.ended_date:
            return "หมดเวลาการประเมินแล้ว / The grading period has ended."

        return None

    def is_open(self, now=None):
        return self.get_closed_reason(now) is None

    def revoke(self):
        self.status = "revoked"
        self.save()

    @classmethod
    def get_active(cls, student_grade):
        """The current (non-revoked) invitation for student_grade's assigned
        mentor, or None."""
        mentor = student_grade.grader.mentor if student_grade.grader else None
        if not mentor:
            return None
        return cls.objects(
            student_grade=student_grade, mentor=mentor, status__ne="revoked"
        ).first()

    @classmethod
    def get_or_create_active(cls, student_grade):
        """Return the invitation for student_grade's current mentor, creating
        one if needed. Invitations for a previously assigned mentor are
        revoked so their links stop working."""
        mentor = student_grade.grader.mentor if student_grade.grader else None
        if not mentor:
            return None

        cls.objects(
            student_grade=student_grade, mentor__ne=mentor, status__ne="revoked"
        ).update(set__status="revoked")

        invitation = cls.get_active(student_grade)
        if invitation:
            return invitation

        invitation = cls(
            student_grade=student_grade,
            round_grade=student_grade.round_grade,
            mentor=mentor,
        )
        invitation.save()
        return invitation

    @classmethod
    def regenerate(cls, student_grade):
        """Revoke every link for student_grade and issue a fresh one."""
        cls.objects(student_grade=student_grade, status__ne="revoked").update(
            set__status="revoked"
        )
        return cls.get_or_create_active(student_grade)
