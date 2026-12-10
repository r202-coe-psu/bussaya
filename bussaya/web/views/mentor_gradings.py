"""Public (no login) rubric page a company supervisor opens from the
student-specific link emailed to them. See models.mentor_gradings."""

import datetime

import mongoengine as me
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from bussaya import models
from bussaya.models import rubrics as rubric_models

from .admin import round_grades as admin_round_grades
from .. import forms

module = Blueprint("mentor_gradings", __name__, url_prefix="/mentor-grading")


def get_selected_levels(rubric_score, criteria):
    """{criterion_id: level} from what was saved before: the stored level,
    or the closest level to a typed-in score."""
    if not rubric_score:
        return {}

    selected = {}
    for criterion in criteria:
        cs = rubric_score.get_score_for(criterion.id)
        if not cs or cs.score is None:
            continue
        selected[str(criterion.id)] = cs.level or rubric_models.guess_level_from_score(
            cs.score, criterion.max_score
        )
    return selected


@module.after_request
def no_referrer(response):
    # The token in the URL is the only credential: keep it out of Referer
    # headers and shared caches.
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@module.route("/<token>", methods=["GET", "POST"])
def grade(token):
    invitation = models.MentorGradingInvitation.objects(token=token).first()
    if not invitation:
        abort(404)

    try:
        student_grade = invitation.student_grade
        student = student_grade.student
        round_grade = invitation.round_grade
        class_ = round_grade.class_
        mentor = invitation.mentor
    except me.DoesNotExist:
        abort(404)

    try:
        organization_name = mentor.organization.name if mentor.organization else ""
    except me.DoesNotExist:
        organization_name = ""
    try:
        project = student_grade.project
    except me.DoesNotExist:
        project = None

    closed_reason = invitation.get_closed_reason()
    round_grade_rubric = rubric_models.get_or_create_round_grade_rubric(round_grade)
    criteria = round_grade_rubric.get_sorted_criteria() if round_grade_rubric else []

    if not invitation.opened_date:
        invitation.opened_date = datetime.datetime.now()
        invitation.save()

    form = forms.mentor_gradings.MentorRubricForm()
    if request.method == "GET":
        form.comment.data = student_grade.comment

    selected_levels = get_selected_levels(student_grade.get_rubric_score(), criteria)
    missing_criteria = []

    can_submit = round_grade_rubric and not closed_reason
    if can_submit and form.validate_on_submit():
        selected_levels = {
            str(c.id): request.form.get(f"level-{c.id}", "") for c in criteria
        }
        missing_criteria = [
            c
            for c in criteria
            if selected_levels[str(c.id)] not in rubric_models.RUBRIC_LEVEL_RATIOS
        ]

        if not missing_criteria:
            criterion_scores_data = [
                {
                    "criterion_id": str(c.id),
                    "level": selected_levels[str(c.id)],
                    "score": rubric_models.get_level_score(
                        selected_levels[str(c.id)], c.max_score
                    ),
                }
                for c in criteria
            ]
            now = datetime.datetime.now()
            student_grade.comment = form.comment.data or ""
            admin_round_grades.save_rubric_score(
                student_grade, round_grade_rubric, criterion_scores_data
            )
            student_grade.updated_date = now
            student_grade.save()

            invitation.submitted_date = now
            invitation.save()

            flash(
                "บันทึกผลการประเมินเรียบร้อยแล้ว / Your evaluation has been saved.",
                "success",
            )
            return redirect(url_for("mentor_gradings.grade", token=token))

    return render_template(
        "/mentor_gradings/grade.html.j2",
        invitation=invitation,
        student_grade=student_grade,
        student=student,
        round_grade=round_grade,
        class_=class_,
        mentor=mentor,
        organization_name=organization_name,
        project=project,
        round_grade_rubric=round_grade_rubric,
        criteria=criteria,
        closed_reason=closed_reason,
        form=form,
        selected_levels=selected_levels,
        missing_criteria=missing_criteria,
        level_ratios=rubric_models.RUBRIC_LEVEL_RATIOS,
    )
