import datetime
import markdown
from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    send_file,
    request,
    jsonify,
    flash,
    current_app,
)
from flask_login import login_required, current_user
from pypdf import PdfReader, PdfWriter
import io
import tempfile
import os


import mongoengine as me

from bussaya import models
from bussaya.web import forms, acl
from bussaya import utils
from bussaya.models import rubrics as rubric_models
from bussaya.utils import mentor_grading
from bussaya.utils.mailer import Mailer
from flask_wtf.csrf import generate_csrf

module = Blueprint("round_grades", __name__, url_prefix="/round_grades")


def get_lecturers_project_of_student(student):
    lecturers = []
    if not student:
        return lecturers
    project = student.get_project()
    if project:
        for advisor in project.advisors:
            lecturers.append(advisor)
        for committee in project.committees:
            lecturers.append(committee)

    return lecturers


def create_student_grade(round_grade, student, lecturer):
    grader = models.Grader(lecturer=lecturer)
    student_grade = models.StudentGrade(
        class_=round_grade.class_,
        round_grade=round_grade,
        student=student,
        grader=grader,
    )
    if not student:
        return

    project = student.get_project()
    if project:
        student_grade.project = project

    student_grade.save()


def create_student_grade_profile(round_grade):
    # Project create after round_grade has been created.
    class_ = round_grade.class_
    for student in models.User.objects(username__in=class_.student_ids):
        for lecturer in get_lecturers_project_of_student(student):
            if not models.StudentGrade.objects(
                class_=class_,
                student=student,
                grader__lecturer=lecturer,
                round_grade=round_grade,
                project=student.get_project(),
            ):
                create_student_grade(round_grade, student, lecturer)


def get_grading_student(class_, lecturer):
    students = models.User.objects(username__in=class_.student_ids)
    projects = models.Project.objects(
        (me.Q(creator__in=students) | me.Q(students__in=students))
        & (me.Q(advisors=lecturer) | me.Q(committees=lecturer)),
        status="active",
    )
    grading_students = []
    for p in projects:
        if p.creator not in grading_students:
            grading_students.append(p.creator)

        for s in p.students:
            if s not in grading_students:
                grading_students.append(s)

    return grading_students


def check_and_create_student_grade_profile(round_grade, lecturer):
    student_grades = models.StudentGrade.objects(
        grader__lecturer=lecturer, round_grade=round_grade
    )

    for student_grade in student_grades:
        projects = models.Project.objects(
            me.Q(students=student_grade.student)
            & (me.Q(advisors=lecturer) | me.Q(committees=lecturer)),
            status="active",
        )
        if not projects:
            student_grade.delete()

    for student in get_grading_student(round_grade.class_, lecturer):
        if not models.StudentGrade.objects(
            class_=round_grade.class_,
            student=student,
            grader__lecturer=lecturer,
            round_grade=round_grade,
        ).first():
            create_student_grade(round_grade, student, lecturer)


def check_and_create_mentor_grade_profile(round_grade):
    student_grades = models.StudentGrade.objects(
        grader__mentor__ne=None, round_grade=round_grade
    )
    class_ = round_grade.class_

    for student_grade in student_grades:
        projects = models.Project.objects(
            me.Q(students=student_grade.student),
            status="active",
        )
        if not projects:
            student_grade.delete()

    students = models.User.objects(username__in=class_.student_ids)
    projects = models.Project.objects(
        (me.Q(creator__in=students) | me.Q(students__in=students)),
        status="active",
    )

    grading_students = []
    for p in projects:
        if p.creator not in grading_students:
            grading_students.append(p.creator)

        for s in p.students:
            if s not in grading_students:
                grading_students.append(s)

    for student in grading_students:
        if (
            student
            and not models.StudentGrade.objects(
                class_=round_grade.class_,
                student=student,
                round_grade=round_grade,
                project=student.get_project(),
                grader__lecturer=None,
            ).first()
        ):
            student_grade = models.StudentGrade(
                class_=round_grade.class_,
                student=student,
                project=student.get_project(),
                round_grade=round_grade,
            )
            student_grade.save()


def get_criterion_scores_map(student_grade):
    rubric_score = models.RubricScore.objects(student_grade=student_grade).first()
    if not rubric_score:
        return {}
    return {str(cs.criterion_id): cs.score for cs in rubric_score.criterion_scores}


def get_criterion_levels_map(student_grade, round_grade_rubric):
    """{criterion_id: level} as saved, or the closest level to a typed-in
    score when no level was stored."""
    rubric_score = models.RubricScore.objects(student_grade=student_grade).first()
    if not rubric_score:
        return {}

    levels = {}
    for cs in rubric_score.criterion_scores:
        if cs.score is None:
            continue
        criterion = round_grade_rubric.get_criterion(str(cs.criterion_id))
        levels[str(cs.criterion_id)] = cs.level or rubric_models.guess_level_from_score(
            cs.score, criterion.max_score if criterion else 0
        )
    return levels


def clean_level(level):
    return level if level in rubric_models.RUBRIC_LEVEL_RATIOS else ""


def get_final_grade_scale(user):
    """Minimum total-score percentage required for each final grade, derived
    from User.get_point_to_grade's own thresholds so this stays in sync with
    the actual grade computation instead of duplicating the numbers."""

    point_boundaries = [3.75, 3.25, 2.75, 2.25, 1.75, 1.25, 0.75, 0]
    return [
        (user.get_point_to_grade(point), (point / 4.0) * 100)
        for point in point_boundaries
    ]


def build_rubric_grading_form(form_class, student_grades, round_grade_rubric):
    form = form_class()
    for student_grade in student_grades:
        scores_map = get_criterion_scores_map(student_grade)
        criterion_scores = [
            {"criterion_id": str(c.id), "score": scores_map.get(str(c.id))}
            for c in round_grade_rubric.get_sorted_criteria()
        ]
        form.gradings.append_entry(
            {
                "student_id": str(student_grade.student.id),
                "criterion_scores": criterion_scores,
                "comment": student_grade.comment,
            }
        )
    return form


def save_rubric_score(student_grade, round_grade_rubric, criterion_scores_data):
    """Upsert the RubricScore for student_grade from submitted per-criterion
    scores, clamp each into [0, criterion.max_score], then recompute and set
    student_grade.result from the rubric total (or "-" if not fully scored)."""

    rubric_score = models.RubricScore.objects(student_grade=student_grade).first()
    if not rubric_score:
        rubric_score = models.RubricScore(
            student_grade=student_grade, round_grade_rubric=round_grade_rubric
        )
    else:
        rubric_score.round_grade_rubric = round_grade_rubric

    criterion_scores = []
    for entry in criterion_scores_data:
        criterion = round_grade_rubric.get_criterion(entry["criterion_id"])
        score = entry.get("score")
        if criterion and score is not None:
            max_s = criterion.max_score if criterion.max_score > 0 else 100.0
            score = max(0, min(score, max_s))
        criterion_scores.append(
            models.CriterionScore(
                criterion_id=entry["criterion_id"],
                score=score,
                level=entry.get("level") or "",
            )
        )
    rubric_score.criterion_scores = criterion_scores
    rubric_score.save()

    if rubric_score.is_complete():
        point = rubric_score.get_point()
        student_grade.result = student_grade.student.get_point_to_grade(point)
    else:
        student_grade.result = "-"

    student_grade.save()
    return rubric_score


@module.route("/<class_id>")
@login_required
def index(class_id):
    class_ = models.Class.objects.get(id=class_id)
    return render_template("/round_grades/index.html.j2", class_=class_)


@module.route("/<round_grade_type>/view")
@acl.roles_required("admin")
def view(round_grade_type):
    class_id = request.args.get("class_id", None)
    if not class_id:
        return redirect(url_for("dashboard.index"))

    class_ = models.Class.objects.get(id=class_id)
    round_grade = models.RoundGrade.objects(
        type=round_grade_type, class_=class_
    ).first()
    if not round_grade:
        round_grade = models.RoundGrade(type=round_grade_type, class_=class_)
        round_grade.save()

    if round_grade.is_in_time():
        return redirect(
            url_for("admin.round_grades.grading", round_grade_id=round_grade.id)
        )

    student_grades = models.StudentGrade.objects(
        class_=class_,
        grader__lecturer=current_user._get_current_object(),
        round_grade=round_grade,
    )
    student_grades = sorted(
        student_grades,
        key=lambda s: (
            [advisor.username for advisor in s.project.advisors],
            s.student.username,
        ),
    )

    round_grade_rubric = rubric_models.get_or_create_round_grade_rubric(round_grade)
    mentor_grades = get_mentor_grades(round_grade)

    return render_template(
        "/admin/round_grades/view.html.j2",
        user=current_user,
        class_=class_,
        round_grade=round_grade,
        round_grade_rubric=round_grade_rubric,
        final_grade_scale=get_final_grade_scale(current_user._get_current_object()),
        round_grade_type=round_grade_type,
        student_grades=student_grades,
        mentor_grades=mentor_grades,
        show_mentor_grades=bool(mentor_grades)
        or class_.type in models.mentor_gradings.MENTOR_GRADING_CLASS_TYPES,
    )


def get_mentor_grades(round_grade):
    """{student_id: [{"result", "mentor_name", "organization_name", "percentage"}]}
    for the grades company supervisors gave in one round, so admin pages can
    show them beside their own. Grades whose student is gone are skipped."""
    mentor_grades = {}
    for student_grade in models.StudentGrade.objects(
        round_grade=round_grade, grader__mentor__ne=None, grader__lecturer=None
    ):
        try:
            student_id = str(student_grade.student.id)
        except (me.DoesNotExist, AttributeError):
            continue

        try:
            mentor = student_grade.grader.mentor
            mentor_name = mentor.name
        except (me.DoesNotExist, AttributeError):
            mentor, mentor_name = None, "(deleted mentor)"
        try:
            organization_name = mentor.organization.name if mentor else ""
        except (me.DoesNotExist, AttributeError):
            organization_name = ""

        rubric_score = student_grade.get_rubric_score()
        mentor_grades.setdefault(student_id, []).append(
            {
                "result": student_grade.result,
                "mentor_name": mentor_name,
                "organization_name": organization_name,
                "percentage": rubric_score.get_percentage() if rubric_score else None,
            }
        )
    return mentor_grades


@module.route("/<round_grade_type>/approve_report")
@acl.roles_required("admin")
def approve_report(round_grade_type):
    class_id = request.args.get("class_id", None)
    if not class_id:
        return redirect(url_for("dashboard.index"))

    class_ = models.Class.objects.get(id=class_id)
    user = current_user._get_current_object()

    round_grade = models.RoundGrade.objects(
        type=round_grade_type, class_=class_
    ).first()
    if not round_grade:
        round_grade = models.RoundGrade(type=round_grade_type, class_=class_)
        round_grade.save()
    total_student_grades = models.StudentGrade.objects(
        class_=class_, round_grade=round_grade
    )

    total_student_grades = sorted(
        total_student_grades, key=lambda s: s.student.username
    )

    student_grades = []
    if total_student_grades:
        student_grades = [total_student_grades[0]]
        for student_grade in total_student_grades:
            if student_grades[-1].student.username != student_grade.student.username:
                student_grades.append(student_grade)

    signatures = []
    is_not_expireds = []

    for student_grade in student_grades:
        report = student_grade.student.get_report(class_, round_grade.type)
        if report and report.file:
            try:
                # ดึงเนื้อหาของไฟล์จาก GridFS
                file_content = report.file.read()  # ใช้ read() เพื่อดึงเนื้อหาของไฟล์

                # ตรวจสอบใบรับรองในไฟล์ PDF
                signature, is_not_expired = utils.verrify_pdf.extract_certificates(
                    file_content, "certificates/certificate_key.pem"
                )
                signatures.append(signature)
                is_not_expireds.append(is_not_expired)

            except Exception as e:

                """
                debug code

                print(f"❌ ไม่สามารถอ่านไฟล์ PDF: {e}")
                """

                signatures.append(None)
                is_not_expireds.append(None)
        else:

            """
            #####debug code
            print("❌ ไม่พบไฟล์ในรายงาน")
            """

            signatures.append(None)
            is_not_expireds.append(None)

    return render_template(
        "/admin/round_grades/approve-report.html.j2",
        user=current_user,
        class_=class_,
        round_grade=round_grade,
        round_grade_type=round_grade_type,
        student_grades=student_grades,
        signatures=signatures,
        is_not_expireds=is_not_expireds,
    )


@module.route("/<round_grade_type>/view_total")
@acl.roles_required("admin")
def view_total(round_grade_type):
    class_id = request.args.get("class_id", None)
    if not class_id:
        return redirect(url_for("dashboard.index"))

    class_ = models.Class.objects.get(id=class_id)
    user = current_user._get_current_object()

    round_grade = models.RoundGrade.objects(
        type=round_grade_type, class_=class_
    ).first()
    if not round_grade:
        round_grade = models.RoundGrade(type=round_grade_type, class_=class_)
        round_grade.save()
    total_student_grades = models.StudentGrade.objects(
        class_=class_, round_grade=round_grade
    )

    total_student_grades = sorted(
        total_student_grades, key=lambda s: s.student.username
    )

    student_grades = []
    if total_student_grades:
        student_grades = [total_student_grades[0]]
        for student_grade in total_student_grades:
            if student_grades[-1].student.username != student_grade.student.username:
                student_grades.append(student_grade)

    return render_template(
        "/admin/round_grades/view-total.html.j2",
        user=user,
        class_=class_,
        round_grade=round_grade,
        round_grade_type=round_grade_type,
        student_grades=student_grades,
    )


@module.route("/<round_grade_type>/view_grade_summary")
@acl.roles_required("admin")
def view_grade_summary(round_grade_type):
    class_id = request.args.get("class_id", None)
    if not class_id:
        return redirect(url_for("dashboard.index"))

    class_ = models.Class.objects.get(id=class_id)
    user = current_user._get_current_object()

    round_grade = models.RoundGrade.objects(
        type=round_grade_type, class_=class_
    ).first()
    if not round_grade:
        round_grade = models.RoundGrade(type=round_grade_type, class_=class_)
        round_grade.save()
    total_student_grades = models.StudentGrade.objects(
        class_=class_, round_grade=round_grade
    )

    total_student_grades = sorted(
        total_student_grades, key=lambda s: s.student.username
    )

    student_grades = []
    if total_student_grades:
        student_grades = [total_student_grades[0]]
        for student_grade in total_student_grades:
            if student_grades[-1].student.username != student_grade.student.username:
                student_grades.append(student_grade)

    return render_template(
        "/admin/round_grades/view-grade-summary.html.j2",
        user=user,
        class_=class_,
        round_grade=round_grade,
        round_grade_type=round_grade_type,
        student_grades=student_grades,
    )


def count_lecturer_given_grade(lecturer_grades):
    given_grade = 0
    for grade in lecturer_grades:
        if grade.result != "-":
            given_grade += 1

    return given_grade


@module.route("/<round_grade_type>/view_advisor")
@acl.roles_required("admin")
def view_advisor_grade(round_grade_type):
    class_id = request.args.get("class_id", None)
    if not class_id:
        return redirect(url_for("dashboard.index"))

    class_ = models.Class.objects.get(id=class_id)
    user = current_user._get_current_object()

    round_grade = models.RoundGrade.objects(
        type=round_grade_type, class_=class_
    ).first()
    if not round_grade:
        round_grade = models.RoundGrade(type=round_grade_type, class_=class_)
        round_grade.save()
    total_student_grades = models.StudentGrade.objects(
        class_=class_, round_grade=round_grade, grader__lecturer__ne=None
    )
    lecturers = set([s.grader.lecturer for s in total_student_grades])
    lecturers = sorted(lecturers, key=lambda l: (l.first_name, l.last_name))

    # print([lec.first_name for lec in lecturers])

    total_student_grades = sorted(
        total_student_grades, key=lambda s: s.student.username
    )

    student_grades = []
    if total_student_grades:
        student_grades = [total_student_grades[0]]
        for student_grade in total_student_grades:
            if student_grades[-1].student.username != student_grade.student.username:
                student_grades.append(student_grade)

    return render_template(
        "/admin/round_grades/view-advisor-grade.html.j2",
        user=user,
        class_=class_,
        round_grade=round_grade,
        round_grade_type=round_grade_type,
        count_lecturer_given_grade=count_lecturer_given_grade,
        student_grades=student_grades,
        lecturers=lecturers,
    )


@module.route("/<round_grade_id>/grading", methods=["GET", "POST"])
@acl.roles_required("admin")
def grading(round_grade_id):
    round_grade = models.RoundGrade.objects.get(id=round_grade_id)
    class_ = round_grade.class_
    if not round_grade.is_in_time():
        return redirect(
            url_for(
                "admin.round_grades.view",
                class_id=class_.id,
                round_grade_type=round_grade.type,
            )
        )

    user = current_user._get_current_object()
    check_and_create_student_grade_profile(round_grade, user)
    student_grades = models.StudentGrade.objects.all().filter(
        round_grade=round_grade, grader__lecturer=user
    )
    student_grades = sorted(student_grades, key=lambda s: (s.student.username))

    student_grades = sorted(
        student_grades,
        key=lambda s: (
            [advisor.username for advisor in s.project.advisors],
            s.student.username,
        ),
    )

    round_grade_rubric = rubric_models.get_or_create_round_grade_rubric(round_grade)
    form = (
        build_rubric_grading_form(
            forms.round_grades.GroupRubricGradingForm,
            student_grades,
            round_grade_rubric,
        )
        if round_grade_rubric
        else forms.round_grades.GroupRubricGradingForm()
    )

    rubric_templates = models.RubricTemplate.objects(class_type=class_.type).order_by(
        "-status", "name"
    )
    rubric_has_scores = bool(
        round_grade_rubric
        and models.RubricScore.objects(round_grade_rubric=round_grade_rubric).first()
    )

    return render_template(
        "/admin/round_grades/grading.html.j2",
        form=form,
        class_=class_,
        round_grade=round_grade,
        round_grade_rubric=round_grade_rubric,
        rubric_templates=rubric_templates,
        rubric_has_scores=rubric_has_scores,
        user=user,
        student_grades=student_grades,
        final_grade_scale=get_final_grade_scale(user),
        is_admin=True,
        endpoint_prefix="admin.round_grades",
    )


@module.route("/<round_grade_id>/select-rubric", methods=["POST"])
@acl.roles_required("admin")
def select_rubric(round_grade_id):
    round_grade = models.RoundGrade.objects.get(id=round_grade_id)

    template = models.RubricTemplate.objects(id=request.form.get("template_id")).first()
    if not template:
        flash("Rubric template not found.", "error")
        return redirect(
            url_for("admin.round_grades.grading", round_grade_id=round_grade.id)
        )

    existing = models.RoundGradeRubric.objects(round_grade=round_grade).first()
    if existing and models.RubricScore.objects(round_grade_rubric=existing).first():
        flash(
            "Cannot change the rubric: scores have already been entered for this round.",
            "warning",
        )
        return redirect(
            url_for("admin.round_grades.grading", round_grade_id=round_grade.id)
        )

    rubric_models.set_round_grade_rubric(round_grade, template)
    flash(f'Rubric set to "{template.name}".', "success")
    return redirect(
        url_for("admin.round_grades.grading", round_grade_id=round_grade.id)
    )


@module.route("/<round_grade_id>/submit-grade", methods=["GET", "POST"])
@acl.roles_required("admin")
def submit_grade(round_grade_id):
    round_grade = models.RoundGrade.objects.get(id=round_grade_id)
    class_ = round_grade.class_
    user = current_user._get_current_object()
    # student_grades = models.StudentGrade.objects(round_grade=round_grade, lecturer=user)

    round_grade_rubric = rubric_models.get_or_create_round_grade_rubric(round_grade)
    form = forms.round_grades.GroupRubricGradingForm()
    if not round_grade_rubric or not form.validate_on_submit():
        return redirect(
            url_for("admin.round_grades.grading", round_grade_id=round_grade_id)
        )

    for grading in form.gradings.data:
        student = models.User.objects.get(id=grading["student_id"])
        student_grade = models.StudentGrade.objects(
            student=student,
            class_=class_,
            round_grade=round_grade,
            grader__lecturer=user,
        ).first()

        if not student_grade:
            continue

        student_grade.comment = grading.get("comment") or ""
        save_rubric_score(
            student_grade, round_grade_rubric, grading["criterion_scores"]
        )
        student_grade.save()

        if student_grade.result != "-":
            meetings = models.MeetingReport.objects(
                class_=class_, owner=student_grade.student, status=None
            )
            for meeting in meetings:
                meeting.status = "approved"
                meeting.approver = current_user._get_current_object()
                meeting.approver_ip_address = request.headers.get(
                    "X-Forwarded-For", request.remote_addr
                )
                meeting.remark += "\n\n-> approve by admin"
                meeting.save()

    return redirect(
        url_for(
            "admin.round_grades.view",
            class_id=class_.id,
            round_grade_type=round_grade.type,
        )
    )


@module.route("/<round_grade_id>/submit-grade-one", methods=["POST"])
@acl.roles_required("admin")
def submit_grade_one(round_grade_id):
    from flask_wtf.csrf import validate_csrf
    from wtforms import ValidationError

    round_grade = models.RoundGrade.objects.get(id=round_grade_id)
    class_ = round_grade.class_
    user = current_user._get_current_object()

    if not round_grade.is_in_time():
        return jsonify({"ok": False, "error": "Grading window is closed."}), 400

    payload = request.get_json(silent=True) or {}

    try:
        validate_csrf(payload.get("csrf_token"))
    except ValidationError:
        return jsonify({"ok": False, "error": "Invalid CSRF token."}), 400

    round_grade_rubric = rubric_models.get_or_create_round_grade_rubric(round_grade)
    if not round_grade_rubric:
        return jsonify({"ok": False, "error": "No active rubric."}), 400

    student = models.User.objects(id=payload.get("student_id")).first()
    if not student:
        return jsonify({"ok": False, "error": "Student not found."}), 404

    student_grade = models.StudentGrade.objects(
        student=student,
        class_=class_,
        round_grade=round_grade,
        grader__lecturer=user,
    ).first()
    if not student_grade:
        return jsonify({"ok": False, "error": "Grading record not found."}), 404

    criterion_scores_data = []
    for entry in payload.get("criterion_scores", []):
        score = entry.get("score")
        try:
            score = float(score) if score not in (None, "") else None
        except (TypeError, ValueError):
            score = None
        criterion_scores_data.append(
            {"criterion_id": entry.get("criterion_id"), "score": score}
        )

    student_grade.comment = payload.get("comment") or ""
    save_rubric_score(student_grade, round_grade_rubric, criterion_scores_data)
    student_grade.save()

    if student_grade.result != "-":
        meetings = models.MeetingReport.objects(
            class_=class_, owner=student_grade.student, status=None
        )
        for meeting in meetings:
            meeting.status = "approved"
            meeting.approver = user
            meeting.approver_ip_address = request.headers.get(
                "X-Forwarded-For", request.remote_addr
            )
            meeting.remark += "\n\n-> approve by admin"
            meeting.save()

    scored = sum(1 for c in criterion_scores_data if c["score"] is not None)
    actual_grade, caused = student.get_actual_grade(student_grade.round_grade)

    return jsonify(
        {
            "ok": True,
            "scored": scored,
            "total": len(criterion_scores_data),
            "result_display": student_grade.get_result_display(),
            "average_grade": student.get_average_grade(student_grade.round_grade),
            "actual_grade": actual_grade,
            "caused": caused or [],
        }
    )


def get_mentor_grading_link(invitation):
    base_url = current_app.config.get("SITE_BASE_URL", "")
    if base_url:
        return mentor_grading.build_link(base_url, invitation.token)
    return url_for("mentor_gradings.grade", token=invitation.token, _external=True)


def get_mentor_invitations(class_, student_grades):
    """{student_grade_id: active MentorGradingInvitation or None} for classes
    whose supervisors grade through an emailed link, else {}."""
    if class_.type not in models.mentor_gradings.MENTOR_GRADING_CLASS_TYPES:
        return {}

    invitations = {}
    for student_grade in student_grades:
        try:
            invitation = models.MentorGradingInvitation.get_active(student_grade)
        except me.DoesNotExist:
            invitation = None
        invitations[str(student_grade.id)] = invitation
    return invitations


@module.route("/<round_grade_id>/submit-mentor-grade", methods=["GET", "POST"])
@acl.roles_required("admin")
def submit_mentor_grade(round_grade_id):
    round_grade = models.RoundGrade.objects.get(id=round_grade_id)
    class_ = round_grade.class_
    user = current_user._get_current_object()
    # student_grades = models.StudentGrade.objects(round_grade=round_grade, lecturer=user)

    check_and_create_mentor_grade_profile(round_grade)
    student_grades = models.StudentGrade.objects.filter(
        round_grade=round_grade, grader__lecturer=None
    )
    student_grades = sorted(student_grades, key=lambda s: (s.student.username))

    student_grades = sorted(
        student_grades,
        key=lambda s: (s.student.username,),
    )

    round_grade_rubric = rubric_models.get_or_create_round_grade_rubric(round_grade)

    form = forms.round_grades.GroupMentorRubricGradingForm()

    mentors = models.Mentor.objects(status="active")
    mentor_choices = [
        (str(mentor.id), f"{mentor.name} - {mentor.organization.name}")
        for mentor in mentors
    ]
    mentor_choices = [("-", "-")] + mentor_choices

    if request.method == "GET" and round_grade_rubric:
        for s in student_grades:
            scores_map = get_criterion_scores_map(s)
            levels_map = get_criterion_levels_map(s, round_grade_rubric)
            criterion_scores = [
                {
                    "criterion_id": str(c.id),
                    "score": scores_map.get(str(c.id)),
                    "level": levels_map.get(str(c.id), ""),
                }
                for c in round_grade_rubric.get_sorted_criteria()
            ]
            form.gradings.append_entry(
                {
                    "student_id": str(s.student.id),
                    "criterion_scores": criterion_scores,
                    "comment": s.comment,
                    "mentor_id": (
                        str(s.grader.mentor.id) if s.grader and s.grader.mentor else ""
                    ),
                }
            )
    for i in range(len(form.gradings)):
        form.gradings[i].mentor_id.choices = mentor_choices

    if not round_grade_rubric or not form.validate_on_submit():
        return render_template(
            "/admin/round_grades/submit-mentor-grade.html.j2",
            class_=class_,
            round_grade=round_grade,
            round_grade_rubric=round_grade_rubric,
            form=form,
            student_grades=student_grades,
            mentor_invitations=get_mentor_invitations(class_, student_grades),
            get_mentor_grading_link=get_mentor_grading_link,
            mentor_link_csrf_token=generate_csrf(),
            final_grade_scale=get_final_grade_scale(user),
            level_ratios=rubric_models.RUBRIC_LEVEL_RATIOS,
        )

    for grading in form.gradings.data:
        student = models.User.objects.get(id=grading["student_id"])
        mentor = None

        if grading["mentor_id"] != "-":
            mentor = models.Mentor.objects(id=grading["mentor_id"]).first()

        project = student.get_project()
        student_grade = models.StudentGrade.objects(
            student=student,
            class_=class_,
            project=project,
            round_grade=round_grade,
            grader__lecturer=None,
        ).first()

        if not student_grade:
            continue

        student_grade.grader.mentor = mentor
        student_grade.comment = grading.get("comment") or ""
        criterion_scores_data = [
            {**entry, "level": clean_level(entry.get("level"))}
            for entry in grading["criterion_scores"]
        ]
        save_rubric_score(student_grade, round_grade_rubric, criterion_scores_data)
        student_grade.updated_date = datetime.datetime.now()

        student_grade.save()

    return redirect(
        url_for(
            "admin.round_grades.view",
            class_id=class_.id,
            round_grade_type=round_grade.type,
        )
    )


@module.route("/<round_grade_id>/submit-mentor-grade-one", methods=["POST"])
@acl.roles_required("admin")
def submit_mentor_grade_one(round_grade_id):
    """Save one student's mentor, rubric levels/scores and comment from the
    Grade popup on the mentor grading page, like submit_grade_one does for
    lecturers."""
    from flask_wtf.csrf import validate_csrf
    from wtforms import ValidationError

    round_grade = models.RoundGrade.objects.get(id=round_grade_id)
    class_ = round_grade.class_
    payload = request.get_json(silent=True) or {}

    try:
        validate_csrf(payload.get("csrf_token"))
    except ValidationError:
        return jsonify({"ok": False, "error": "Invalid CSRF token."}), 400

    round_grade_rubric = rubric_models.get_or_create_round_grade_rubric(round_grade)
    if not round_grade_rubric:
        return jsonify({"ok": False, "error": "No active rubric."}), 400

    student = models.User.objects(id=payload.get("student_id")).first()
    if not student:
        return jsonify({"ok": False, "error": "Student not found."}), 404

    student_grade = models.StudentGrade.objects(
        student=student,
        class_=class_,
        project=student.get_project(),
        round_grade=round_grade,
        grader__lecturer=None,
    ).first()
    if not student_grade:
        return jsonify({"ok": False, "error": "Grading record not found."}), 404

    mentor_id = payload.get("mentor_id")
    if "mentor_id" in payload:
        mentor = None
        if mentor_id and mentor_id != "-":
            mentor = models.Mentor.objects(id=mentor_id, status="active").first()
            if not mentor:
                return jsonify({"ok": False, "error": "Mentor not found."}), 404
        student_grade.grader.mentor = mentor

    criterion_scores_data = []
    for entry in payload.get("criterion_scores", []):
        score = entry.get("score")
        try:
            score = float(score) if score not in (None, "") else None
        except (TypeError, ValueError):
            score = None
        criterion_scores_data.append(
            {
                "criterion_id": entry.get("criterion_id"),
                "score": score,
                "level": clean_level(entry.get("level")) if score is not None else "",
            }
        )

    student_grade.comment = payload.get("comment") or ""
    save_rubric_score(student_grade, round_grade_rubric, criterion_scores_data)
    student_grade.updated_date = datetime.datetime.now()
    student_grade.save()

    scored = sum(1 for c in criterion_scores_data if c["score"] is not None)
    actual_grade, caused = student.get_actual_grade(student_grade.round_grade)

    return jsonify(
        {
            "ok": True,
            "scored": scored,
            "total": len(criterion_scores_data),
            "result_display": student_grade.get_result_display(),
            "average_grade": student.get_average_grade(student_grade.round_grade),
            "actual_grade": actual_grade,
            "caused": caused or [],
        }
    )


@module.route(
    "/<round_grade_id>/mentor-links/<student_grade_id>/resend", methods=["POST"]
)
@acl.roles_required("admin")
def resend_mentor_link(round_grade_id, student_grade_id):
    """Revoke the supervisor's current link for one student, issue a new one
    and email it right away."""
    from flask_wtf.csrf import validate_csrf
    from wtforms import ValidationError

    round_grade = models.RoundGrade.objects.get(id=round_grade_id)
    student_grade = models.StudentGrade.objects.get(
        id=student_grade_id, round_grade=round_grade
    )
    redirect_url = url_for(
        "admin.round_grades.submit_mentor_grade", round_grade_id=round_grade.id
    )

    try:
        validate_csrf(request.form.get("csrf_token"))
    except ValidationError:
        flash("Invalid CSRF token, please try again.", "error")
        return redirect(redirect_url)

    if not student_grade.grader or not student_grade.grader.mentor:
        flash("Assign a mentor to this student and save first.", "warning")
        return redirect(redirect_url)

    invitation = models.MentorGradingInvitation.regenerate(student_grade)
    sent, error = mentor_grading.send_invitation(
        invitation, Mailer(current_app.config), get_mentor_grading_link(invitation)
    )

    mentor = invitation.mentor
    if sent:
        flash(f"New rubric link sent to {mentor.name} ({mentor.email}).", "success")
    else:
        flash(
            f"New link created, but the email to {mentor.name} failed: {error}. "
            "You can copy the link and send it yourself.",
            "error",
        )
    return redirect(redirect_url)


@module.route("/<round_grade_id>/set-time", methods=["GET", "POST"])
@acl.roles_required("admin")
def set_time(round_grade_id):
    round_grade = models.RoundGrade.objects.get(id=round_grade_id)
    round_grade_type = round_grade.type
    class_ = round_grade.class_
    form = forms.round_grades.RoundGradeForm(obj=round_grade)

    # print(round_grade.started_date)
    if not form.validate_on_submit():
        return render_template(
            "admin/round_grades/set-time.html.j2",
            form=form,
            class_=class_,
            round_grade=round_grade,
            round_grade_type=round_grade.type,
        )

    form.populate_obj(round_grade)
    round_grade.save()

    create_student_grade_profile(round_grade)

    return redirect(
        url_for(
            "admin.round_grades.view",
            round_grade_type=round_grade.type,
            class_id=class_.id,
        )
    )


@module.route("/<round_grade_id>/reset-grading")
@acl.roles_required("admin")
def reset_grading(round_grade_id):
    round_grade = models.RoundGrade.objects.get(id=round_grade_id)
    round_grade_type = round_grade.type
    class_ = round_grade.class_

    lecturers = models.User.objects(roles="lecturer")

    for user in lecturers:
        check_and_create_student_grade_profile(round_grade, user)

    return redirect(
        url_for(
            "admin.round_grades.view",
            round_grade_type=round_grade.type,
            class_id=class_.id,
        )
    )


@module.route("/<round_grade_id>/release", methods=["GET", "POST"])
@acl.roles_required("admin")
def change_release_status(round_grade_id):
    round_grade = models.RoundGrade.objects.get(id=round_grade_id)
    round_grade.release_status = (
        "released" if round_grade.release_status == "unreleased" else "unreleased"
    )

    round_grade.save()

    return redirect(
        url_for(
            "admin.round_grades.view",
            round_grade_type=round_grade.type,
            class_id=round_grade.class_.id,
        )
    )


@module.route(
    "/<class_id>/<round_grade_type>/view_advisor_students/<advisor_id>",
    methods=["GET", "POST"],
)
@acl.roles_required("admin")
def view_advisor_students(round_grade_type, class_id, advisor_id):
    advisor = models.User.objects.get(id=advisor_id)

    class_ = models.Class.objects.get(id=class_id)
    student_ids = class_.student_ids
    round_grade = models.RoundGrade.objects(
        type=round_grade_type, class_=class_
    ).first()
    if not round_grade:
        round_grade = models.RoundGrade(type=round_grade_type, class_=class_)
        round_grade.save()
    total_student_grades = models.StudentGrade.objects(
        class_=class_, round_grade=round_grade
    )

    total_student_grades = sorted(
        total_student_grades, key=lambda s: s.student.username
    )

    student_grades = []
    if total_student_grades:
        student_grades = [total_student_grades[0]]
        for student_grade in total_student_grades:
            if student_grades[-1].student.username != student_grade.student.username:
                student_grades.append(student_grade)

    project_infos = []

    for student_grade in student_grades:
        student = student_grade.student
        if advisor in student.get_project().advisors:
            project_infos.append(
                {
                    "project": student.get_project(),
                    "student": student,
                }
            )

    return render_template(
        "admin/round_grades/view-advisor-students.html.j2",
        advisor=advisor,
        round_grade_type=round_grade_type,
        round_grade=round_grade,
        class_=class_,
        student_grades=student_grades,
        project_infos=project_infos,
    )
