"""Helpers for recording immutable snapshots of balance operations."""

import logging

from django.db import DatabaseError

from budget.models import AuditEvent, BudgetMonth, BudgetCategory, PocketUser, SubBalance

logger = logging.getLogger(__name__)


def record_audit_event(
    *,
    actor,
    owner,
    action,
    object_type,
    object_id,
    object_label,
    main_balance=None,
    money_entry=None,
    sub_balance=None,
    main_balance_id_snapshot=None,
    money_entry_id_snapshot=None,
    sub_balance_id_snapshot=None,
    before=None,
    after=None,
):
    """Persist an operation snapshot without relying on live related records."""
    if main_balance_id_snapshot is None and main_balance is not None:
        main_balance_id_snapshot = main_balance.pk
    if money_entry_id_snapshot is None and money_entry is not None:
        money_entry_id_snapshot = money_entry.pk
    if sub_balance_id_snapshot is None and sub_balance is not None:
        sub_balance_id_snapshot = sub_balance.pk

    return AuditEvent.objects.create(
        actor=actor,
        actor_name=actor.get_username(),
        actor_role="admin" if actor.is_staff else "user",
        owner=owner,
        owner_name=(
            owner.name
            if owner
            else actor.get_full_name().strip() or actor.get_username()
        ),
        owner_email=owner.email if owner else actor.email or "",
        action=action,
        object_type=object_type,
        object_id=object_id,
        object_label=object_label,
        main_balance_id=main_balance_id_snapshot,
        main_balance_name=main_balance.name if main_balance else "",
        month_label=main_balance.month_label if main_balance else "",
        money_entry_id=money_entry_id_snapshot,
        money_entry_category=money_entry.category if money_entry else "",
        money_entry_amount=money_entry.amount if money_entry else None,
        sub_balance_id=sub_balance_id_snapshot,
        sub_balance_name=sub_balance.name if sub_balance else "",
        sub_balance_amount=sub_balance.allocated_amount if sub_balance else None,
        before=before or {},
        after=after or {},
    )


def record_auth_audit_event(*, actor, action):
    """Record a successful authentication event with its timestamp."""
    owner = PocketUser.objects.filter(auth_user=actor).first()
    if owner is None and actor.email:
        owner = PocketUser.objects.filter(email__iexact=actor.email).first()

    action_label = "logged in" if action == "user_login" else "logged out"
    label = owner.name if owner else actor.get_full_name().strip() or actor.get_username()
    return record_audit_event(
        actor=actor,
        owner=owner,
        action=action,
        object_type="authentication",
        object_id=actor.pk,
        object_label=f"{label} {action_label}",
        before={"status": "authenticated"} if action == "user_logout" else {},
        after={"status": "authenticated"} if action == "user_login" else {},
    )


def record_email_audit_event(
    *,
    owner: PocketUser,
    recipient: str,
    email_type: str,
    subject: str,
    actor=None,
    budget_month: BudgetMonth | None = None,
    budget_months: list[BudgetMonth] | None = None,
    sub_balance: SubBalance | None = None,
    category: BudgetCategory | None = None,
) -> AuditEvent | None:
    """Record a successfully sent email without storing its private body."""
    if budget_month is None and sub_balance is not None:
        budget_month = sub_balance.budget_month
    related_months = budget_months or ([budget_month] if budget_month else [])
    primary_month = related_months[0] if related_months else budget_month
    action = "manual_email_sent" if actor is not None else "system_email_sent"
    actor_name = (
        actor.get_full_name().strip() or actor.get_username()
        if actor is not None
        else "System"
    )
    actor_role = (
        ("admin" if actor.is_staff else "user") if actor is not None else "system"
    )
    balance_names = [
        month.name or month.category or f"Main Balance {month.pk}"
        for month in related_months
    ]
    after = {
        "email_type": email_type,
        "recipient": recipient,
        "subject": subject,
        "delivery": "Sent",
    }
    if related_months:
        after["main_balance_ids"] = [month.pk for month in related_months]
        after["main_balance_names"] = balance_names
    if category is not None:
        after["category"] = category.name
    if sub_balance is not None:
        after["sub_balance"] = sub_balance.name

    related_object_id = (
        category.pk
        if category is not None
        else sub_balance.pk
        if sub_balance is not None
        else primary_month.pk
        if primary_month is not None
        else 0
    )
    try:
        return AuditEvent.objects.create(
            actor=actor,
            actor_name=actor_name[:150],
            actor_role=actor_role,
            owner=owner,
            owner_name=owner.name,
            owner_email=owner.email,
            action=action,
            object_type="email",
            object_id=related_object_id,
            object_label=subject[:255],
            main_balance_id=primary_month.pk if primary_month else None,
            main_balance_name=", ".join(balance_names)[:100],
            month_label=primary_month.month_label if primary_month else "",
            sub_balance_id=sub_balance.pk if sub_balance else None,
            sub_balance_name=sub_balance.name if sub_balance else "",
            after=after,
        )
    except DatabaseError:
        logger.exception(
            "Email was sent but its audit event could not be saved for %s",
            recipient,
        )
        return None
