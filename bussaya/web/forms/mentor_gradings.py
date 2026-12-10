from flask_wtf import FlaskForm
from wtforms import fields, validators


class MentorRubricForm(FlaskForm):
    """Comment plus CSRF. The per-criterion grade levels are radio groups
    named level-<criterion_id>, read straight from request.form because the
    criteria come from the round's rubric snapshot."""

    comment = fields.TextAreaField(
        "ความคิดเห็นเพิ่มเติม / Additional comments",
        validators=[validators.Optional()],
    )
