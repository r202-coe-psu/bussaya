from flask_wtf import FlaskForm
from wtforms import fields, validators


class EmailTemplateForm(FlaskForm):
    subject = fields.StringField("Subject", validators=[validators.DataRequired()])
    body = fields.TextAreaField(
        "Body", validators=[validators.DataRequired()], render_kw={"rows": 10}
    )


TEST_EMAIL_PLAIN = "plain"


class TestEmailForm(FlaskForm):
    recipient = fields.EmailField(
        "Recipient", validators=[validators.DataRequired(), validators.Email()]
    )
    template_type = fields.SelectField(
        "Email content",
        choices=[(TEST_EMAIL_PLAIN, "Plain test message")],
        default=TEST_EMAIL_PLAIN,
    )
