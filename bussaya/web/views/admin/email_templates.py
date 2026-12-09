import datetime

from flask import Blueprint, current_app, flash, render_template, redirect, request, url_for
from flask_login import current_user

from bussaya import models
from bussaya.utils.mailer import Mailer
from bussaya.web import forms, acl

module = Blueprint("email_templates", __name__, url_prefix="/email_templates")


@module.route("")
@acl.roles_required("admin")
def index():
    templates = [
        {
            "type": type_key,
            "label": type_label,
            "template": models.EmailTemplate.objects(type=type_key).first(),
        }
        for type_key, type_label in models.EMAIL_TEMPLATE_TYPE
    ]

    return render_template("admin/email_templates/index.html.j2", templates=templates)


@module.route("/<template_type>/edit", methods=["GET", "POST"])
@acl.roles_required("admin")
def edit(template_type):
    if template_type not in dict(models.EMAIL_TEMPLATE_TYPE):
        return redirect(url_for("admin.email_templates.index"))

    template = models.EmailTemplate.get_or_create_default(template_type)

    form = forms.email_templates.EmailTemplateForm(obj=template)

    if not form.validate_on_submit():
        return render_template(
            "admin/email_templates/edit.html.j2", form=form, template=template
        )

    form.populate_obj(template)
    template.last_updated_by = current_user._get_current_object()
    template.save()

    return redirect(url_for("admin.email_templates.index"))


def _build_test_email(template_type):
    if template_type == forms.email_templates.TEST_EMAIL_PLAIN:
        now = datetime.datetime.now().strftime("%d %B %Y %H:%M:%S")
        subject = "[Bussaya] Test email"
        body = (
            "This is a test email from Bussaya.\n"
            "\n"
            f"Sent by: {current_user.fullname} ({current_user.username})\n"
            f"Sent at: {now}\n"
            "\n"
            "If you received this, outgoing email is configured correctly.\n"
        )
        return subject, body

    template = models.EmailTemplate.get_or_create_default(template_type)
    subject, body = template.render_sample()
    return f"[TEST] {subject}", body


@module.route("/test", methods=["GET", "POST"])
@acl.roles_required("admin")
def send_test():
    form = forms.email_templates.TestEmailForm()
    form.template_type.choices = [
        (forms.email_templates.TEST_EMAIL_PLAIN, "Plain test message")
    ] + [
        (type_key, f"Sample: {type_label}")
        for type_key, type_label in models.EMAIL_TEMPLATE_TYPE
    ]

    if request.method == "GET":
        form.recipient.data = request.args.get("recipient") or current_user.email
        template_type = request.args.get("template_type")
        if template_type in dict(form.template_type.choices):
            form.template_type.data = template_type

    mailer = Mailer(current_app.config)

    if not form.validate_on_submit():
        return render_template(
            "admin/email_templates/test.html.j2", form=form, mailer=mailer
        )

    subject, body = _build_test_email(form.template_type.data)
    sent, error = mailer.send(form.recipient.data, subject, body)

    if sent:
        flash(f"Test email sent to {form.recipient.data}.", "success")
    else:
        flash(f"Failed to send test email to {form.recipient.data}: {error}", "error")

    return redirect(
        url_for(
            "admin.email_templates.send_test",
            template_type=form.template_type.data,
            recipient=form.recipient.data,
        )
    )
