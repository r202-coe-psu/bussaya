from flask_mongoengine.wtf import model_form
from flask_wtf import FlaskForm
from wtforms import fields, validators

from bussaya import models


class RubricTemplateForm(FlaskForm):
    name = fields.StringField("Name", validators=[validators.DataRequired()])
    curriculums = fields.SelectMultipleField(
        "Curriculums", validators=[validators.DataRequired()]
    )
    class_type = fields.SelectField(
        "Class Type",
        choices=models.classes.TYPE_CHOICE,
        validators=[validators.DataRequired()],
    )
    description = fields.TextAreaField(
        "Description (English)", validators=[validators.Optional()]
    )
    description_th = fields.TextAreaField(
        "Description (Thai)", validators=[validators.Optional()]
    )


LEVEL_FIELD_MAP = [
    ("A", "level_A"),
    ("B+", "level_B_plus"),
    ("B", "level_B"),
    ("C+", "level_C_plus"),
    ("C", "level_C"),
    ("D+", "level_D_plus"),
    ("D", "level_D"),
    ("E", "level_E"),
    ("I", "level_I"),
    ("W", "level_W"),
]


class RubricCriterionForm(FlaskForm):
    name = fields.StringField("Name", validators=[validators.DataRequired()])
    description = fields.TextAreaField(
        "Description (English)", validators=[validators.Optional()]
    )
    description_th = fields.TextAreaField(
        "Description (Thai)", validators=[validators.Optional()]
    )
    max_score = fields.FloatField(
        "Max Score",
        validators=[validators.DataRequired(), validators.NumberRange(min=0)],
    )
    clos = fields.SelectMultipleField("CLOs", validators=[validators.Optional()])

    def level_field_pairs(self):
        """[(level, english_field, thai_field), ...] in grade order."""
        return [
            (level, self[field_name], self[f"{field_name}_th"])
            for level, field_name in LEVEL_FIELD_MAP
        ]

    def populate_level_explanations(self, criterion):
        for level, field_name in LEVEL_FIELD_MAP:
            self[field_name].data = criterion.get_level_explanation(level)
            self[f"{field_name}_th"].data = criterion.get_level_explanation_th(level)

    def get_level_explanations(self):
        return [
            models.RubricLevelExplanation(
                level=level,
                explanation=self[field_name].data or "",
                explanation_th=self[f"{field_name}_th"].data or "",
            )
            for level, field_name in LEVEL_FIELD_MAP
        ]


for _level, _field_name in LEVEL_FIELD_MAP:
    setattr(
        RubricCriterionForm,
        _field_name,
        fields.TextAreaField(
            f"Grade {_level} Explanation (English)",
            validators=[validators.Optional()],
        ),
    )
    setattr(
        RubricCriterionForm,
        f"{_field_name}_th",
        fields.TextAreaField(
            f"Grade {_level} Explanation (Thai)",
            validators=[validators.Optional()],
        ),
    )
