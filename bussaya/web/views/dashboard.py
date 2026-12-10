from flask import Blueprint, render_template, request, redirect, url_for
from flask_login import login_required, current_user

from bussaya import models
from .. import forms

import datetime

module = Blueprint("dashboard", __name__, url_prefix="/dashboard")


@module.route("/admin")
@login_required
def index_admin():
    classes = models.Class.objects.all()
    opened_classes = []
    user = current_user._get_current_object()

    for class_ in classes:
        if class_.is_in_time():
            opened_classes.append(class_)

    return render_template(
        "/dashboard/index-admin.html.j2",
        classes=classes,
        opened_classes=opened_classes,
    )


def get_alumni_projects(user, tag=None):
    now = datetime.date.today()
    opened_classes = models.Class.objects(started_date__lte=now, ended_date__gte=now)

    projects = models.Project.objects(
        advisors=user,
        class___nin=opened_classes,
        status="active",
    ).order_by("-id")

    if tag:
        projects = projects.filter(tags=tag)

    return projects


def get_alumni_project_tags(projects):
    tag_counts = {}
    for project in projects:
        for tag in project.tags:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

    return sorted(tag_counts.items(), key=lambda item: (-item[1], item[0]))


@module.route("/alumni-projects")
@login_required
def alumni_projects():
    user = current_user._get_current_object()
    selected_tag = request.args.get("tag", "").strip()

    all_alumni_projects = get_alumni_projects(user)
    projects = get_alumni_projects(user, tag=selected_tag or None)
    tags = get_alumni_project_tags(all_alumni_projects)

    return render_template(
        "/dashboard/alumni-projects.html.j2",
        projects=projects,
        tags=tags,
        selected_tag=selected_tag,
    )


def get_average_plo_achievement(students):
    """Average each PLO's achievement percentage (from User.get_plo_achievement)
    across a set of students, grouped by curriculum since a lecturer may
    advise students from more than one curriculum and PLOs only make sense
    within their own curriculum's context.

    Only counts a student's percentage toward a PLO if the student's own
    curriculum matches that PLO's curriculum, since a student's rubric grades
    can touch CLOs/PLOs shared with curriculums they aren't actually enrolled
    in. Students without a curriculum set are skipped."""

    plo_data = {}
    for student in students:
        if not student.curriculum:
            continue
        for item in student.get_plo_achievement():
            plo = item["plo"]
            if not plo.curriculum or plo.curriculum.id != student.curriculum.id:
                continue
            entry = plo_data.setdefault(plo.id, {"plo": plo, "percentages": []})
            entry["percentages"].append(item["percentage"])

    groups_by_curriculum = {}
    for data in plo_data.values():
        plo = data["plo"]
        curriculum = plo.curriculum
        curriculum_key = curriculum.id if curriculum else None
        group = groups_by_curriculum.setdefault(
            curriculum_key, {"curriculum": curriculum, "plos": []}
        )
        group["plos"].append(
            {
                "plo": plo,
                "percentage": sum(data["percentages"]) / len(data["percentages"]),
                "student_count": len(data["percentages"]),
            }
        )

    groups = list(groups_by_curriculum.values())
    for group in groups:
        group["plos"].sort(key=lambda item: item["plo"].code)
    groups.sort(
        key=lambda group: group["curriculum"].name if group["curriculum"] else ""
    )
    return groups


def group_projects_by_class_type(projects, sort_key):
    """Split a flat list of projects into per-class-type groups (e.g. so
    Thesis projects are shown separately from Project/Cooperative ones),
    ordered to match models.classes.TYPE_CHOICE with any unrecognized/missing
    type sorted last."""

    type_order = [choice[0] for choice in models.classes.TYPE_CHOICE]
    type_labels = dict(models.classes.TYPE_CHOICE)

    groups = {}
    for project in projects:
        class_ = project.get_opened_class()
        type_ = class_.type if class_ else None
        groups.setdefault(type_, []).append(project)

    for group_projects in groups.values():
        group_projects.sort(key=sort_key)

    return [
        {
            "type": type_,
            "label": type_labels.get(type_, "Other"),
            "projects": groups[type_],
        }
        for type_ in sorted(
            groups,
            key=lambda t: type_order.index(t) if t in type_order else len(type_order),
        )
    ]


def group_projects_by_class(projects, sort_key):
    """Split projects into one group per open class (the class each
    project's students are currently enrolled in), ordered like
    models.classes.TYPE_CHOICE and then by class name; projects with no open
    class come last."""

    type_order = [choice[0] for choice in models.classes.TYPE_CHOICE]

    groups = {}
    for project in projects:
        class_ = project.get_opened_class()
        key = str(class_.id) if class_ else None
        group = groups.setdefault(
            key,
            {
                "class_": class_,
                "type": class_.type if class_ else None,
                "label": class_.name if class_ else "Other",
                "projects": [],
            },
        )
        group["projects"].append(project)

    for group in groups.values():
        group["projects"].sort(key=sort_key)

    def order(group):
        if not group["class_"]:
            return (1, len(type_order), "")
        type_ = group["type"]
        type_rank = type_order.index(type_) if type_ in type_order else len(type_order)
        return (0, type_rank, group["label"])

    return sorted(groups.values(), key=order)


def index_lecturer():
    now = datetime.date.today()
    opened_classes = models.Class.objects(
        started_date__lte=now, ended_date__gte=now
    ).order_by("-id")
    classes = models.Class.objects.all()
    user = current_user._get_current_object()

    student_ids = []
    for oc in opened_classes:
        student_ids.extend(oc.student_ids)

    students = models.User.objects(username__in=student_ids)

    advisee_projects = models.Project.objects(
        advisors=current_user._get_current_object(),
        students__in=students,
        status="active",
    )
    committee_projects = models.Project.objects(
        committees=current_user._get_current_object(),
        students__in=students,
        status="active",
    )

    alumni_projects_qs = get_alumni_projects(user)
    alumni_projects_count = alumni_projects_qs.count()
    alumni_project_tags = get_alumni_project_tags(alumni_projects_qs)

    advisee_projects = group_projects_by_class(
        advisee_projects,
        sort_key=lambda p: [s.username for s in p.students],
    )

    committee_projects = group_projects_by_class_type(
        committee_projects,
        sort_key=lambda p: (
            [advisor.username for advisor in p.advisors],
            [s.username for s in p.students],
        ),
    )

    pending_meeting_reports = []
    for oc in opened_classes:
        advisees = oc.get_advisees_by_advisors(user)
        if not advisees:
            continue

        meetings = models.Meeting.objects(class_=oc)
        pending_meeting_reports.extend(
            models.MeetingReport.objects(
                meeting__in=meetings,
                owner__in=advisees,
                status__in=["wait", "late-report", None],
            )
        )

    pending_meeting_reports.sort(key=lambda r: r.created_date)
    pending_meeting_reports_count = len(pending_meeting_reports)
    pending_meeting_reports = pending_meeting_reports[:10]

    # Only students enrolled in a currently open class: a project qualifies
    # above when any one of its students is, so its other members may not be.
    open_student_ids = set(student_ids)
    plo_students = set()
    for group in advisee_projects + committee_projects:
        for project in group["projects"]:
            plo_students.update(
                student
                for student in project.students
                if getattr(student, "username", None) in open_student_ids
            )
    average_plo_achievement = get_average_plo_achievement(plo_students)

    return render_template(
        "/dashboard/index-lecturer.html.j2",
        classes=classes,
        opened_classes=opened_classes,
        average_plo_achievement=average_plo_achievement,
        alumni_projects_count=alumni_projects_count,
        alumni_project_tags=alumni_project_tags,
        advisee_projects=advisee_projects,
        committee_projects=committee_projects,
        pending_meeting_reports=pending_meeting_reports,
        pending_meeting_reports_count=pending_meeting_reports_count,
    )


def index_student():
    projects = models.Project.objects(
        students=current_user._get_current_object(), status="active"
    )

    classes = models.Class.objects.all()
    available_class = []
    user = current_user._get_current_object()

    for class_ in classes:
        if class_.is_in_time() and user.username in class_.student_ids:
            available_class.append(class_)

    return render_template(
        "/dashboard/index-student.html.j2",
        projects=projects,
        available_class=available_class,
    )


def index_user():
    return render_template("/dashboard/index-user.html.j2")


@module.route("/")
@login_required
def index():
    user = current_user
    dev = request.args.get("dev")
    if dev == "test":
        return index_student()
    elif "CoE-lecturer" in user.roles or "lecturer" in user.roles:
        return index_lecturer()
    elif "student" in user.roles:
        return index_student()
    elif "admin" in user.roles:
        return redirect(url_for("dashboard.index_admin"))

    return index_user()


def index_voting():
    now = datetime.datetime.now()
    user = current_user._get_current_object()
    election = models.Election.objects(
        started_date__lte=now,
        ended_date__gte=now,
    ).first()

    if not election:
        if "admin" in user.roles:
            return render_template("/dashboard/index-admin.html.j2")
        elif "CoE-lecturer" in user.roles:
            return render_template("/dashboard/index-lecturer.html.j2")

        return render_template("/votings/timeout.html.j2")

    voting = models.Voting.objects(user=user, election=election)

    if voting:
        if "admin" in user.roles:
            return render_template("/dashboard/index-admin.html.j2")
        elif "CoE-lecturer" in user.roles:
            return render_template("/dashboard/index-lecturer.html.j2")
        return index_user()

    projects = models.Project.objects(class_=election.class_, status="active")

    form = forms.votings.VotingForm()

    project_choices = [("", "กรุณาเลือกโปรเจค")]
    project_choices.extend(
        [
            (
                str(project.id),
                "{} ({})".format(project.name, ", ".join(project.student_ids)),
            )
            for project in projects
        ]
    )
    form.projects.choices = project_choices

    if not form.validate_on_submit():
        return render_template(
            "/votings/vote.html.j2",
            form=form,
            now=datetime.datetime.now(),
            election=election,
        )

    voting = models.Voting(
        user=current_user._get_current_object(),
        election=election,
        class_=election.class_,
        raw_voting_projects=form.projects.data,
    )
    for project_id in form.projects.data:
        project = models.Project.objects.get(id=project_id)
        if project:
            voting.projects.append(project)
    voting.save()

    return render_template("/votings/waiting-results.html.j2")
