"""Organizations and mentors for students on cooperative projects.

Any signed-in user can browse organizations, create a new one and add mentors
(company supervisors) to it, so students do not have to wait for an admin.
Editing stays with whoever created the record, or an admin.
"""

import datetime
import math

import mongoengine as me
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from bussaya import models
from bussaya.web import forms

module = Blueprint("organizations", __name__, url_prefix="/organizations")

ORGANIZATIONS_PER_PAGE = 20


def get_next_url():
    """A local path to return to after saving, e.g. the project edit page."""
    next_url = request.args.get("next", "")
    if next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return None


def can_edit(record, owner_field):
    user = current_user._get_current_object()
    return user.has_roles("admin") or getattr(record, owner_field) == user


def get_active_organization(organization_id):
    organization = models.Organization.objects(
        id=organization_id, status="active"
    ).first()
    if not organization:
        abort(404)
    return organization


@module.route("")
@login_required
def index():
    query = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int)
    if not page or page < 1:
        page = 1

    organizations = models.Organization.objects(status="active")
    if query:
        organizations = organizations.filter(
            me.Q(name__icontains=query)
            | me.Q(website__icontains=query)
            | me.Q(address__icontains=query)
        )
    organizations = organizations.order_by("name")

    total = organizations.count()
    total_pages = max(1, math.ceil(total / ORGANIZATIONS_PER_PAGE))
    page = min(page, total_pages)

    return render_template(
        "organizations/index.html.j2",
        organizations=organizations.skip((page - 1) * ORGANIZATIONS_PER_PAGE).limit(
            ORGANIZATIONS_PER_PAGE
        ),
        query=query,
        page=page,
        total_pages=total_pages,
        total=total,
        next_url=get_next_url(),
    )


@module.route("/create", methods=["GET", "POST"], defaults=dict(organization_id=None))
@module.route("/<organization_id>/edit", methods=["GET", "POST"])
@login_required
def create_or_edit(organization_id):
    organization = None
    if organization_id:
        organization = get_active_organization(organization_id)
        if not can_edit(organization, "creator"):
            abort(403)

    form = forms.organizations.OrganizationForm(obj=organization)
    next_url = get_next_url()

    if form.validate_on_submit():
        name = form.name.data.strip()
        duplicate = models.Organization.objects(name__iexact=name).first()
        if duplicate and duplicate != organization:
            form.name.errors.append(
                "This organization already exists. Search for it and add your mentor there."
            )
        else:
            user = current_user._get_current_object()
            now = datetime.datetime.now()
            if not organization:
                organization = models.Organization(
                    created_date=now, status="active", creator=user
                )
            form.populate_obj(organization)
            organization.name = name
            organization.updated_date = now
            organization.last_updated_by = user
            organization.save()

            return redirect(
                url_for(
                    "organizations.view",
                    organization_id=organization.id,
                    next=next_url,
                )
            )

    return render_template(
        "organizations/create-or-edit.html.j2",
        form=form,
        organization=organization,
        next_url=next_url,
    )


@module.route("/<organization_id>")
@login_required
def view(organization_id):
    organization = get_active_organization(organization_id)
    mentors = models.Mentor.objects(organization=organization, status="active").order_by(
        "name"
    )
    return render_template(
        "organizations/view.html.j2",
        organization=organization,
        mentors=mentors,
        can_edit=can_edit,
        next_url=get_next_url(),
    )


@module.route(
    "/<organization_id>/mentors/add",
    methods=["GET", "POST"],
    defaults=dict(mentor_id=None),
)
@module.route("/<organization_id>/mentors/<mentor_id>/edit", methods=["GET", "POST"])
@login_required
def add_or_edit_mentor(organization_id, mentor_id):
    organization = get_active_organization(organization_id)

    mentor = None
    if mentor_id:
        mentor = models.Mentor.objects(
            id=mentor_id, organization=organization, status="active"
        ).first()
        if not mentor:
            abort(404)
        if not can_edit(mentor, "adder"):
            abort(403)

    form = forms.organizations.MentorForm(obj=mentor)
    next_url = get_next_url()

    if form.validate_on_submit():
        name = form.name.data.strip()
        # Mentor names are unique across all organizations in the database.
        duplicate = models.Mentor.objects(name__iexact=name).first()
        if duplicate and duplicate != mentor:
            if duplicate.organization == organization:
                form.name.errors.append(
                    "This mentor is already listed for this organization."
                )
            else:
                other = duplicate.organization.name if duplicate.organization else "another organization"
                form.name.errors.append(
                    f"A mentor with this name is already listed at {other}. "
                    "Add a distinguishing detail to the name, or ask an admin."
                )
        else:
            user = current_user._get_current_object()
            now = datetime.datetime.now()
            if not mentor:
                mentor = models.Mentor(
                    created_date=now,
                    status="active",
                    adder=user,
                    organization=organization,
                )
            form.populate_obj(mentor)
            mentor.name = name
            mentor.updated_date = now
            mentor.last_updated_by = user
            mentor.save()

            flash(
                f"Saved mentor {mentor.name}. You can now choose them as a mentor on your project.",
                "success",
            )
            if next_url:
                return redirect(next_url)
            return redirect(
                url_for("organizations.view", organization_id=organization.id)
            )

    return render_template(
        "organizations/add-or-edit-mentor.html.j2",
        form=form,
        organization=organization,
        mentor=mentor,
        next_url=next_url,
    )
