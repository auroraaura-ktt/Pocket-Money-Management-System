"""Automatic monthly report schedules.

Schedule A — Monthly case report for the PREVIOUS calendar month.
    Fires on the 1st day of each month at 00:00 (project time zone).
    Reuses the existing monthly report generation and email service.
    Example: on 1 Nov it sends the report for October.

Schedule B — Actual spending report for balances with at least one estimate.
    Fires on the 14th and 28th, covering days 1-13 and 14-27 respectively.
    It includes every category with spending and compares actuals to estimates.

Schedule C — Actual spending report for balances with no estimates.
    Fires on the 15th and the last day of the month, covering days 1-15 and
    16-end respectively. It includes every category with spending.

All schedules:
- are triggered once per day by ``budget.middleware.AutoEmailMiddleware``
  (and can be run manually or from an external cron at 00:00 with
  ``python manage.py send_monthly_schedules``),
- deduplicate delivery through the existing ``ReportEmailLog`` model using
  dedicated, non-colliding ``report_type`` keys, so retries / restarts never
  resend a report that was already delivered,
- are fully independent of each other and of the existing category-specific
  and monthly-full automated emails (each runs inside its own try/except and
  uses its own dedup key, so one failing never blocks the others).

No database migration is required: the new dedup keys are stored as plain
strings in ``ReportEmailLog.report_type`` like the existing ``cat_<id>`` keys.
"""

import calendar
import logging
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.utils import timezone
from django.utils.html import escape

from budget.currency import format_mmk
from budget.models import BudgetCategory, BudgetMonth, DailyExpense, ReportEmailLog
from budget.services.email_service import (
    # Reuse the private SMTP sender so the from-name / SMTP handling is
    # identical to every other report email in the project.
    _send_email,
    send_monthly_report_email,
)
from budget.services.audit_service import record_email_audit_event
from budget.services.report_service import generate_monthly_report

logger = logging.getLogger(__name__)

# Isolated dedup keys stored in ReportEmailLog.report_type (<= 20 chars).
MONTHLY_PREVIOUS = "monthly_prev"      # Schedule A
ESTIMATED_FIRST_WINDOW = "actual_1_13"  # Schedule B
ESTIMATED_SECOND_WINDOW = "actual_14_27"
NO_ESTIMATE_FIRST_HALF = "zero_1_15"   # Schedule C
NO_ESTIMATE_SECOND_HALF = "zero_16_end"

MONTHLY_PREVIOUS_DAY = 1
ESTIMATED_FIRST_REPORT_DAY = 14
ESTIMATED_SECOND_REPORT_DAY = 28
NO_ESTIMATE_FIRST_HALF_DAY = 15


def _previous_month(year: int, month: int) -> tuple[int, int]:
    """Return (year, month) of the calendar month before the given one."""
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _already_sent(budget_month_id: int, report_type: str) -> bool:
    budget_month = BudgetMonth.objects.filter(pk=budget_month_id).first()
    if budget_month is None:
        return False
    return ReportEmailLog.objects.filter(
        budget_month__user_id=budget_month.user_id,
        budget_month__year=budget_month.year,
        budget_month__month=budget_month.month,
        report_type=report_type,
    ).exists()


def _log_sent(budget_month_id: int, report_type: str) -> None:
    ReportEmailLog.objects.get_or_create(
        budget_month_id=budget_month_id, report_type=report_type
    )


def _one_balance_per_month(budget_months):
    seen = set()
    for budget_month in budget_months.order_by("user_id", "year", "month", "id"):
        key = (budget_month.user_id, budget_month.year, budget_month.month)
        if key not in seen:
            seen.add(key)
            yield budget_month


def _month_balance_ids(budget_month: BudgetMonth) -> list[int]:
    return list(
        BudgetMonth.objects.filter(
            user_id=budget_month.user_id,
            year=budget_month.year,
            month=budget_month.month,
        ).values_list("id", flat=True)
    )


# ---------------------------------------------------------------------------
# Schedule A — monthly case report for the previous calendar month (day 1)
# ---------------------------------------------------------------------------
def send_previous_month_report(today: date, force: bool = False) -> dict:
    """Generate and email the monthly report for the previous calendar month."""
    year, month = _previous_month(today.year, today.month)
    results = {"sent": [], "skipped": [], "failed": []}

    budget_months = BudgetMonth.objects.select_related("user").filter(
        year=year, month=month
    )
    if not budget_months.exists():
        results["skipped"].append(f"No budget months for {year}-{month:02d}")
        return results

    for budget_month in _one_balance_per_month(budget_months):
        related_month_ids = _month_balance_ids(budget_month)
        if force:
            ReportEmailLog.objects.filter(
                budget_month_id__in=related_month_ids,
                report_type=MONTHLY_PREVIOUS,
            ).delete()
        elif _already_sent(budget_month.id, MONTHLY_PREVIOUS):
            results["skipped"].append(f"{budget_month.month_label} — already sent")
            continue

        user = budget_month.user
        try:
            report = generate_monthly_report(budget_month.id)
        except Exception:
            logger.exception(
                "Failed to generate monthly report for %s", budget_month.month_label
            )
            results["skipped"].append(f"{budget_month.month_label} — report error")
            results["failed"].append(f"{budget_month.month_label} — report error")
            continue

        if send_monthly_report_email(user.email, user.name, report):
            related_months = list(
                BudgetMonth.objects.filter(pk__in=related_month_ids).order_by("id")
            )
            record_email_audit_event(
                owner=user,
                recipient=user.email,
                email_type="scheduled_previous_month_report",
                subject=f"Previous-month report — {budget_month.month_label}",
                budget_months=related_months,
            )
            _log_sent(budget_month.id, MONTHLY_PREVIOUS)
            results["sent"].append(f"{budget_month.month_label} — monthly previous")
        else:
            # Not logged on purpose so the send can be retried later.
            results["skipped"].append(f"{budget_month.month_label} — email not sent")
            results["failed"].append(f"{budget_month.month_label} — email not sent")

    return results



# ---------------------------------------------------------------------------
# Schedule B/C — actual spending overview
# ---------------------------------------------------------------------------
def _build_spending_html(
    user_name: str,
    main_balance_name: str,
    period_label: str,
    rows: list[dict],
    direct_total: Decimal,
    sub_balance_total: Decimal,
    transactions: list[dict],
) -> str:
    table_rows = "".join(
        "<tr>"
        f"<td style=\"padding:8px;border-bottom:1px solid #e5e7eb;\">{escape(row['balance_name'])}</td>"
        f"<td style=\"padding:8px;border-bottom:1px solid #e5e7eb;\">{escape(row['name'])}</td>"
        f"<td style=\"padding:8px;text-align:right;border-bottom:1px solid #e5e7eb;\">{format_mmk(row['budget']) if row['budget'] > 0 else 'No estimate'}</td>"
        f"<td style=\"padding:8px;text-align:right;border-bottom:1px solid #e5e7eb;\">{format_mmk(row['actual'])}</td>"
        f"<td style=\"padding:8px;text-align:right;border-bottom:1px solid #e5e7eb;\">{row['comparison']}</td>"
        "</tr>"
        for row in rows
    )
    transaction_rows = "".join(
        "<tr>"
        f"<td style='padding:8px;border-bottom:1px solid #e5e7eb;'>{escape(str(item['date']))}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #e5e7eb;'>{escape(item['balance_name'])}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #e5e7eb;'>{escape(item['category_name'])}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #e5e7eb;'>{escape(item['note'] or 'No note')}</td>"
        f"<td style='padding:8px;text-align:right;border-bottom:1px solid #e5e7eb;'>{format_mmk(item['amount'])}</td>"
        "</tr>"
        for item in transactions
    )
    if not transaction_rows:
        transaction_rows = (
            "<tr><td colspan='5' style='padding:8px;'>No spending recorded in this period.</td></tr>"
        )
    return f"""
    <html><body style="font-family: Arial, sans-serif; max-width: 700px; margin: auto;">
    <h1 style="color: #2563eb;">Actual Spent Report</h1>
    <p>Hello <strong>{escape(user_name)}</strong>,</p>
    <p>Here is your actual spending for <strong>{period_label}</strong>.
    All categories with spending are included; categories with an estimate
    also show an actual-versus-estimate comparison.</p>

    <div style="background: #fff7ed; padding: 16px; border-radius: 8px; margin: 16px 0;">
        <h2 style="margin-top: 0;">Category Spending and Budget Comparison</h2>
        <table style="width: 100%; border-collapse: collapse;">
            <tr style="background: #fed7aa;">
                <th style="padding: 8px; text-align: left;">Balance</th>
                <th style="padding: 8px; text-align: left;">Category</th>
                <th style="padding: 8px; text-align: right;">Budget estimate</th>
                <th style="padding: 8px; text-align: right;">Actually spent</th>
                <th style="padding: 8px; text-align: right;">Comparison</th>
            </tr>
            {table_rows}
            <tr><td colspan="4" style="padding: 8px;"><strong>{escape(main_balance_name)} — Direct Actual Spending</strong></td>
                <td style="padding: 8px; text-align: right;"><strong>{format_mmk(direct_total)}</strong></td>
            </tr>
            <tr><td colspan="4" style="padding: 8px;"><strong>Sub-Balance Actual Spending</strong></td>
                <td style="padding: 8px; text-align: right;"><strong>{format_mmk(sub_balance_total)}</strong></td>
            </tr>
            <tr>
                <td colspan="4" style="padding: 8px;"><strong>Combined Actual Spending</strong></td>
                <td style="padding: 8px; text-align: right;">
                    <strong>{format_mmk(direct_total + sub_balance_total)}</strong>
                </td>
            </tr>
        </table>
    </div>

    <h2>Transactions Included in This Report</h2>
    <table style="width:100%;border-collapse:collapse;">
      <tr style="background:#fed7aa;">
        <th style="padding:8px;text-align:left;">Date</th>
        <th style="padding:8px;text-align:left;">Balance</th>
        <th style="padding:8px;text-align:left;">Category</th>
        <th style="padding:8px;text-align:left;">Note</th>
        <th style="padding:8px;text-align:right;">Amount spent</th>
      </tr>
      {transaction_rows}
    </table>

    <p style="color: #6b7280; font-size: 0.9em; margin-top: 32px;">
        This report was generated by Pocket Money Management System.
    </p>
    </body></html>
    """


def _send_spending_overview(
    today: date,
    start_day: int,
    end_day: int,
    report_type: str,
    *,
    require_estimates: bool,
    force: bool = False,
) -> dict:
    """Send all actual category spending for one reporting window."""
    results = {"sent": [], "skipped": [], "failed": []}
    start_date = date(today.year, today.month, start_day)
    end_date = date(today.year, today.month, end_day)

    budget_months = BudgetMonth.objects.select_related("user").filter(
        year=today.year, month=today.month
    )
    if not budget_months.exists():
        results["skipped"].append(
            f"No budget months for {today.year}-{today.month:02d}"
        )
        return results

    month_name = settings.MONTH_NAMES[today.month]
    period_label = f"{month_name} {today.year} (Days {start_day}-{end_day})"

    for budget_month in budget_months.order_by("user_id", "year", "month", "id"):
        balance_id = budget_month.id
        balance_name = (
            budget_month.name
            or budget_month.category
            or f"Main Balance {balance_id}"
        )
        has_estimates = BudgetCategory.objects.filter(
            budget_month_id=balance_id,
            estimated_amount__gt=0,
        ).exists()
        if has_estimates != require_estimates:
            continue

        if force:
            ReportEmailLog.objects.filter(
                budget_month_id=balance_id,
                report_type=report_type,
            ).delete()
        elif ReportEmailLog.objects.filter(
            budget_month_id=balance_id,
            report_type=report_type,
        ).exists():
            results["skipped"].append(
                f"{budget_month.month_label} — {balance_name} — already sent"
            )
            continue

        categories = list(
            BudgetCategory.objects.filter(budget_month_id=balance_id)
            .select_related("sub_balance")
            .order_by("id")
        )
        category_by_id = {category.id: category for category in categories}
        expenses = list(
            DailyExpense.objects.filter(
                budget_month_id=balance_id,
                expense_date__gte=start_date,
                expense_date__lte=end_date,
            )
            .select_related("category", "sub_balance")
            .order_by("expense_date", "id")
        )
        actual_by_category: dict[int, Decimal] = {}
        for expense in expenses:
            actual_by_category[expense.category_id] = (
                actual_by_category.get(expense.category_id, Decimal("0"))
                + abs(expense.amount)
            )

        rows = []
        for category_id, actual in actual_by_category.items():
            category = category_by_id[category_id]
            budget = category.estimated_amount
            if budget > 0:
                difference = budget - actual
                if difference > 0:
                    comparison = f"Under by {format_mmk(difference)}"
                elif difference < 0:
                    comparison = f"Over by {format_mmk(difference)}"
                else:
                    comparison = "On budget"
            else:
                comparison = "No estimate"
            rows.append(
                {
                    "name": category.name,
                    "balance_name": (
                        category.sub_balance.name
                        if category.sub_balance_id
                        else balance_name
                    ),
                    "actual": actual,
                    "budget": budget,
                    "comparison": comparison,
                }
            )
        rows.sort(
            key=lambda row: (
                row["balance_name"].casefold(),
                row["name"].casefold(),
            )
        )
        if not rows:
            results["skipped"].append(
                f"{budget_month.month_label} — no spending in reporting period"
            )
            continue

        transactions = [
            {
                "date": expense.expense_date,
                "balance_name": (
                    expense.sub_balance.name
                    if expense.sub_balance_id
                    else balance_name
                ),
                "category_name": expense.category.name,
                "note": expense.note,
                "amount": abs(expense.amount),
            }
            for expense in expenses
        ]

        direct_total = sum(
            (
                abs(expense.amount)
                for expense in expenses
                if expense.sub_balance_id is None
            ),
            Decimal("0"),
        )
        sub_balance_total = sum(
            (
                abs(expense.amount)
                for expense in expenses
                if expense.sub_balance_id is not None
            ),
            Decimal("0"),
        )
        user = budget_month.user
        subject = (
            f"Pocket Money — {balance_name} Actual Spending Report ({period_label})"
        )
        html = _build_spending_html(
            user.name,
            balance_name,
            period_label,
            rows,
            direct_total,
            sub_balance_total,
            transactions,
        )

        if _send_email(user.email, subject, html):
            record_email_audit_event(
                owner=user,
                recipient=user.email,
                email_type="scheduled_spending_report",
                subject=subject,
                budget_month=budget_month,
            )
            _log_sent(budget_month.id, report_type)
            results["sent"].append(
                f"{budget_month.month_label} — {balance_name} — actual spending"
            )
        else:
            # Not logged on purpose so the send can be retried later.
            result_label = f"{budget_month.month_label} — {balance_name}"
            results["skipped"].append(f"{result_label} — email not sent")
            results["failed"].append(f"{result_label} — email not sent")

    return results


def send_no_estimate_overview(today: date, force: bool = False) -> dict:
    """Send all-zero-estimate balances their current 15-day spending report."""
    last_day = calendar.monthrange(today.year, today.month)[1]
    if today.day <= NO_ESTIMATE_FIRST_HALF_DAY or force:
        return _send_spending_overview(
            today,
            1,
            NO_ESTIMATE_FIRST_HALF_DAY,
            NO_ESTIMATE_FIRST_HALF,
            require_estimates=False,
            force=force,
        )
    return _send_spending_overview(
        today,
        NO_ESTIMATE_FIRST_HALF_DAY + 1,
        last_day,
        NO_ESTIMATE_SECOND_HALF,
        require_estimates=False,
        force=force,
    )


def send_estimated_overview(today: date, force: bool = False) -> dict:
    """Send balances with estimates for the current completed reporting window."""
    if today.day <= ESTIMATED_FIRST_REPORT_DAY or force:
        start_day = 1
        end_day = ESTIMATED_FIRST_REPORT_DAY - 1
        report_type = ESTIMATED_FIRST_WINDOW
    else:
        start_day = ESTIMATED_FIRST_REPORT_DAY
        end_day = ESTIMATED_SECOND_REPORT_DAY - 1
        report_type = ESTIMATED_SECOND_WINDOW
    return _send_spending_overview(
        today,
        start_day,
        end_day,
        report_type,
        require_estimates=True,
        force=force,
    )


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------
def process_monthly_schedules(
    today: date | None = None, force: bool = False
) -> dict:
    """Run the schedule(s) that are due for ``today``.

    Schedule A runs on the 1st. Balances with estimates run on the 14th and
    28th; balances with no estimates run on the 15th and month-end.
    """
    today = today or timezone.localdate()
    results = {"sent": [], "skipped": [], "failed": []}

    def _merge(sub: dict) -> None:
        results["sent"].extend(sub.get("sent", []))
        results["skipped"].extend(sub.get("skipped", []))
        results["failed"].extend(sub.get("failed", []))

    if force or today.day == MONTHLY_PREVIOUS_DAY:
        try:
            _merge(send_previous_month_report(today, force=force))
        except Exception:
            logger.exception("Schedule A (previous-month report) failed")
            results["skipped"].append("monthly previous — schedule error")
            results["failed"].append("monthly previous — schedule error")

    if force or today.day in (
        ESTIMATED_FIRST_REPORT_DAY,
        ESTIMATED_SECOND_REPORT_DAY,
    ):
        try:
            _merge(send_estimated_overview(today, force=force))
        except Exception:
            logger.exception("Schedule B (estimated spending overview) failed")
            results["skipped"].append("estimated spending overview — schedule error")
            results["failed"].append("estimated spending overview — schedule error")

    last_day = calendar.monthrange(today.year, today.month)[1]
    if force or today.day in (NO_ESTIMATE_FIRST_HALF_DAY, last_day):
        try:
            _merge(send_no_estimate_overview(today, force=force))
        except Exception:
            logger.exception("Schedule C (zero-estimate spending overview) failed")
            results["skipped"].append("zero-estimate spending overview — schedule error")
            results["failed"].append("zero-estimate spending overview — schedule error")

    return results
