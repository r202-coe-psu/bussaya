from .users import User
from .oauth2 import OAuth2Token
from .classes import Class
from .groups import Group
from .projects import Project, ProjectResource, ProjectApproval
from .votings import Voting, Election
from .submissions import (
    Submission,
    FinalSubmission,
    FinalReport,
    ProgressReport,
    Meeting,
    MeetingReport,
)
from .grades import RoundGrade, StudentGrade, Grader
from .organizations import Organization, Mentor
from .curriculums import Curriculum, PLO, CLO
from .rubrics import (
    RUBRIC_GRADE_LEVELS,
    RubricLevelExplanation,
    RubricCriterion,
    RubricTemplate,
    RubricCriterionSnapshot,
    RoundGradeRubric,
    CriterionScore,
    RubricScore,
)
from .notifications import DeadlineNotification
from . import mentor_gradings
from .mentor_gradings import MentorGradingInvitation
from .email_templates import (
    EmailTemplate,
    EMAIL_TEMPLATE_TYPE,
    EMAIL_TEMPLATE_VARIABLES,
)

from flask_mongoengine import MongoEngine

db = MongoEngine()

__all__ = [
    User,
    OAuth2Token,
    Class,
    Group,
    Project,
    ProjectResource,
    ProjectApproval,
    Voting,
    Election,
    Submission,
    FinalSubmission,
    FinalReport,
    ProgressReport,
    Meeting,
    MeetingReport,
    RoundGrade,
    StudentGrade,
    Curriculum,
    PLO,
    CLO,
    RubricLevelExplanation,
    RubricCriterion,
    RubricTemplate,
    RoundGradeRubric,
    RubricScore,
]


def init_db(app):
    db.init_app(app)


def init_mongoengine(settings):
    import mongoengine as me

    dbname = settings.get("MONGODB_DB")
    host = settings.get("MONGODB_HOST", "localhost")
    port = int(settings.get("MONGODB_PORT", "27017"))
    username = settings.get("MONGODB_USERNAME", "")
    password = settings.get("MONGODB_PASSWORD", "")

    me.connect(db=dbname, host=host, port=port, username=username, password=password)
