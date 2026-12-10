import datetime
import unittest

from bson import ObjectId

from bussaya import models
from bussaya.models import rubrics as rubric_models
from bussaya.utils import mentor_grading


def make_invitation(start_offset_days=-1, end_offset_days=1, release_status="unreleased"):
    now = datetime.datetime.now()
    mentor = models.Mentor(id=ObjectId(), name="Supervisor")
    round_grade = models.RoundGrade(
        started_date=now + datetime.timedelta(days=start_offset_days),
        ended_date=now + datetime.timedelta(days=end_offset_days),
        release_status=release_status,
    )
    student_grade = models.StudentGrade(
        round_grade=round_grade, grader=models.Grader(mentor=mentor)
    )
    return models.MentorGradingInvitation(
        student_grade=student_grade, round_grade=round_grade, mentor=mentor
    )


class RubricLevelScoreTest(unittest.TestCase):
    def test_level_score(self):
        self.assertEqual(rubric_models.get_level_score("A", 20), 20)
        self.assertEqual(rubric_models.get_level_score("B+", 40), 35)
        self.assertEqual(rubric_models.get_level_score("W", 40), 0)

    def test_guess_level_from_score(self):
        self.assertEqual(rubric_models.guess_level_from_score(30, 40), "B")
        self.assertEqual(rubric_models.guess_level_from_score(31, 40), "B")
        self.assertEqual(rubric_models.guess_level_from_score(None, 40), "")
        self.assertEqual(rubric_models.guess_level_from_score(10, 0), "")

    def test_ratios_cover_every_grade_level(self):
        self.assertEqual(
            list(rubric_models.RUBRIC_LEVEL_RATIOS), models.RUBRIC_GRADE_LEVELS
        )


class MentorGradingInvitationTest(unittest.TestCase):
    def test_token_is_random_and_long(self):
        a, b = make_invitation(), make_invitation()
        self.assertNotEqual(a.token, b.token)
        self.assertGreaterEqual(len(a.token), 40)

    def test_open_during_grading_window(self):
        self.assertTrue(make_invitation().is_open())

    def test_closed_before_start_and_after_end(self):
        self.assertIn("not started", make_invitation(1, 2).get_closed_reason())
        self.assertIn("ended", make_invitation(-2, -1).get_closed_reason())

    def test_closed_when_released(self):
        invitation = make_invitation(release_status="released")
        self.assertIn("released", invitation.get_closed_reason())

    def test_closed_when_revoked(self):
        invitation = make_invitation()
        invitation.status = "revoked"
        self.assertIn("no longer valid", invitation.get_closed_reason())

    def test_closed_when_another_mentor_assigned(self):
        invitation = make_invitation()
        invitation.student_grade.grader.mentor = models.Mentor(
            id=ObjectId(), name="Someone else"
        )
        self.assertIn("no longer valid", invitation.get_closed_reason())


class BuildLinkTest(unittest.TestCase):
    def test_build_link(self):
        self.assertEqual(
            mentor_grading.build_link("https://example.com/", "tok"),
            "https://example.com/mentor-grading/tok",
        )
        self.assertEqual(mentor_grading.build_link("", "tok"), "")
