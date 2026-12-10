import mongoengine as me
import datetime

from bson.objectid import ObjectId

from .classes import TYPE_CHOICE

RUBRIC_STATUS_CHOICES = ["draft", "active", "archived"]
RUBRIC_GRADE_LEVELS = ["A", "B+", "B", "C+", "C", "D+", "D", "E", "I", "W"]

# Share of a criterion's max score awarded for each grade level, matching the
# level dropdown on the admin mentor-grading page.
RUBRIC_LEVEL_RATIOS = {
    "A": 1.0,
    "B+": 0.875,
    "B": 0.75,
    "C+": 0.625,
    "C": 0.5,
    "D+": 0.375,
    "D": 0.25,
    "E": 0.125,
    "I": 0.0,
    "W": 0.0,
}


def get_level_score(level, max_score):
    return RUBRIC_LEVEL_RATIOS[level] * max_score


def guess_level_from_score(score, max_score):
    """Closest grade level for a numeric score, for prefilling a level
    dropdown when the level itself was not stored."""
    if score is None or not max_score:
        return ""
    ratio = score / max_score
    return min(
        RUBRIC_LEVEL_RATIOS, key=lambda lvl: abs(RUBRIC_LEVEL_RATIOS[lvl] - ratio)
    )


class RubricLevelExplanation(me.EmbeddedDocument):
    level = me.StringField(required=True)
    explanation = me.StringField(default="")
    explanation_th = me.StringField(default="")

    def copy(self):
        return RubricLevelExplanation(
            level=self.level,
            explanation=self.explanation,
            explanation_th=self.explanation_th,
        )


class RubricCriterionMixin:
    """Shared helpers for RubricCriterion and RubricCriterionSnapshot."""

    def get_level_explanation(self, level_name):
        for le in self.level_explanations:
            if le.level == level_name:
                return le.explanation
        return ""

    def get_level_explanation_th(self, level_name):
        for le in self.level_explanations:
            if le.level == level_name:
                return le.explanation_th or ""
        return ""

    def get_level_explanation_bilingual(self, level_name, separator="\n"):
        """English and Thai explanations joined, skipping blanks. Meant for
        plain-text contexts such as title tooltips."""
        parts = [
            self.get_level_explanation(level_name),
            self.get_level_explanation_th(level_name),
        ]
        return separator.join(p for p in parts if p)

    def get_level_explanations_dict(self):
        return {le.level: le.explanation for le in self.level_explanations}

    def get_level_explanations_th_dict(self):
        return {le.level: le.explanation_th or "" for le in self.level_explanations}


class RubricCriterion(RubricCriterionMixin, me.EmbeddedDocument):
    id = me.ObjectIdField(required=True, default=ObjectId)

    name = me.StringField(required=True, max_length=255)
    description = me.StringField(default="")
    description_th = me.StringField(default="")
    max_score = me.FloatField(required=True, default=0)
    plos = me.ListField(me.ReferenceField("PLO", dbref=True))
    clos = me.ListField(me.ReferenceField("CLO", dbref=True))
    order = me.IntField(default=0)
    level_explanations = me.EmbeddedDocumentListField(RubricLevelExplanation)


class RubricTemplate(me.Document):
    meta = {"collection": "rubric_templates"}

    name = me.StringField(required=True, max_length=255)
    curriculums = me.ListField(
        me.ReferenceField("Curriculum", dbref=True), required=True
    )
    class_type = me.StringField(required=True, choices=TYPE_CHOICE)
    description = me.StringField(default="")
    description_th = me.StringField(default="")

    status = me.StringField(
        required=True, default="draft", choices=RUBRIC_STATUS_CHOICES
    )

    criteria = me.EmbeddedDocumentListField(RubricCriterion)

    version = me.IntField(default=1)
    cloned_from = me.ReferenceField("self", dbref=True)

    creator = me.ReferenceField("User", dbref=True)
    created_date = me.DateTimeField(required=True, default=datetime.datetime.now)
    updated_date = me.DateTimeField(
        required=True, default=datetime.datetime.now, auto_now=True
    )

    def is_editable(self):
        return True

    def get_total_max_score(self):
        return sum(c.max_score for c in self.criteria)

    def get_sorted_criteria(self):
        return sorted(self.criteria, key=lambda c: c.order)

    def activate(self):
        RubricTemplate.objects(
            curriculums__in=self.curriculums,
            class_type=self.class_type,
            status="active",
            id__ne=self.id,
        ).update(set__status="archived")
        self.status = "active"
        self.save()

    def archive(self):
        self.status = "archived"
        self.save()

    def clone(self, creator=None):
        clone = RubricTemplate(
            name=self.name,
            curriculums=list(self.curriculums),
            class_type=self.class_type,
            description=self.description,
            description_th=self.description_th,
            status="draft",
            version=self.version + 1,
            cloned_from=self,
            creator=creator or self.creator,
        )
        for criterion in self.criteria:
            level_exps = [le.copy() for le in criterion.level_explanations]
            clone.criteria.append(
                RubricCriterion(
                    name=criterion.name,
                    description=criterion.description,
                    description_th=criterion.description_th,
                    max_score=criterion.max_score,
                    plos=criterion.plos,
                    clos=criterion.clos,
                    order=criterion.order,
                    level_explanations=level_exps,
                )
            )
        clone.save()
        return clone

    @classmethod
    def get_active(cls, curriculums, class_type):
        return cls.objects(
            curriculums__in=curriculums, class_type=class_type, status="active"
        ).first()


class RubricCriterionSnapshot(RubricCriterionMixin, me.EmbeddedDocument):
    id = me.ObjectIdField(required=True, default=ObjectId)

    name = me.StringField(required=True, max_length=255)
    description = me.StringField(default="")
    description_th = me.StringField(default="")
    max_score = me.FloatField(required=True, default=0)
    plos = me.ListField(me.ReferenceField("PLO", dbref=True))
    clos = me.ListField(me.ReferenceField("CLO", dbref=True))
    order = me.IntField(default=0)
    level_explanations = me.EmbeddedDocumentListField(RubricLevelExplanation)


class RoundGradeRubric(me.Document):
    meta = {"collection": "round_grade_rubrics"}

    round_grade = me.ReferenceField(
        "RoundGrade", dbref=True, required=True, unique=True
    )
    template = me.ReferenceField("RubricTemplate", dbref=True, required=True)
    criteria = me.EmbeddedDocumentListField(RubricCriterionSnapshot)

    created_date = me.DateTimeField(required=True, default=datetime.datetime.now)

    def get_sorted_criteria(self):
        return sorted(self.criteria, key=lambda c: c.order)

    def get_total_max_score(self):
        return sum(c.max_score for c in self.criteria)

    def get_criterion(self, criterion_id):
        for criterion in self.criteria:
            if str(criterion.id) == str(criterion_id):
                return criterion
        return None


def _snapshot_criteria(template):
    criteria = []
    for criterion in template.get_sorted_criteria():
        level_exps = [le.copy() for le in criterion.level_explanations]
        criteria.append(
            RubricCriterionSnapshot(
                name=criterion.name,
                description=criterion.description,
                description_th=criterion.description_th,
                max_score=criterion.max_score,
                plos=criterion.plos,
                clos=criterion.clos,
                order=criterion.order,
                level_explanations=level_exps,
            )
        )
    return criteria


def set_round_grade_rubric(round_grade, template):
    """Explicitly assign (or re-assign) the RubricTemplate a round_grade uses,
    snapshotting its current criteria. Overwrites any existing snapshot for
    this round_grade, so callers should confirm no RubricScore already
    references it before calling this for a round_grade that already has
    one (see admin.round_grades.select_rubric)."""

    round_grade_rubric = RoundGradeRubric.objects(round_grade=round_grade).first()
    if not round_grade_rubric:
        round_grade_rubric = RoundGradeRubric(
            round_grade=round_grade, template=template
        )
    else:
        round_grade_rubric.template = template

    round_grade_rubric.criteria = _snapshot_criteria(template)
    round_grade_rubric.save()
    return round_grade_rubric


def get_or_create_round_grade_rubric(round_grade):
    """Lazily snapshot the active RubricTemplate for round_grade.class_.type
    into a RoundGradeRubric, mirroring check_and_create_student_grade_profile's
    lazy-creation pattern. Returns None if no active template exists yet.
    Does not override a rubric already explicitly assigned via
    set_round_grade_rubric."""

    existing = RoundGradeRubric.objects(round_grade=round_grade).first()
    if existing:
        return existing

    class_ = round_grade.class_
    if not class_.curriculums:
        return None

    template = RubricTemplate.get_active(class_.curriculums, class_.type)
    if not template:
        return None

    return set_round_grade_rubric(round_grade, template)


class CriterionScore(me.EmbeddedDocument):
    criterion_id = me.ObjectIdField(required=True)
    score = me.FloatField()
    # Grade level picked (A-W) when the score came from a level dropdown,
    # e.g. by a company supervisor; empty when a score was typed in.
    level = me.StringField(default="")
    comment = me.StringField(default="")


class RubricScore(me.Document):
    meta = {"collection": "rubric_scores"}

    student_grade = me.ReferenceField(
        "StudentGrade", dbref=True, required=True, unique=True
    )
    round_grade_rubric = me.ReferenceField(
        "RoundGradeRubric", dbref=True, required=True
    )
    criterion_scores = me.EmbeddedDocumentListField(CriterionScore)

    created_date = me.DateTimeField(required=True, default=datetime.datetime.now)
    updated_date = me.DateTimeField(
        required=True, default=datetime.datetime.now, auto_now=True
    )

    def get_score_for(self, criterion_id):
        for criterion_score in self.criterion_scores:
            if str(criterion_score.criterion_id) == str(criterion_id):
                return criterion_score
        return None

    def is_complete(self):
        if not self.criterion_scores:
            return False
        return all(cs.score is not None for cs in self.criterion_scores)

    def get_percentage(self):
        scored = [cs for cs in self.criterion_scores if cs.score is not None]
        if not scored:
            return None

        criteria_by_id = {str(c.id): c for c in self.round_grade_rubric.criteria}
        total_score = 0
        total_max = 0
        for cs in scored:
            criterion = criteria_by_id.get(str(cs.criterion_id))
            if not criterion:
                continue
            total_score += cs.score
            total_max += criterion.max_score

        if total_max == 0:
            return None

        return (total_score / total_max) * 100

    def get_point(self):
        percentage = self.get_percentage()
        if percentage is None:
            return None
        return (percentage / 100) * 4.0
