"""Tests for the monthly report schedules.

Schedule A — previous-month report on the 1st.
Schedule B — estimated balance reports on the 14th and 28th.
Schedule C — zero-estimate balance reports on the 15th and month-end.

Email delivery is mocked with Django's locmem backend; no real emails are sent.
These tests are fully isolated and do not touch the existing category-specific
or monthly-full automated email behaviour.
"""

from datetime import date
from decimal import Decimal

from django.core import mail
from django.test import TestCase, override_settings

from budget.models import (
    AuditEvent,
    BudgetCategory,
    BudgetMonth,
    DailyExpense,
    InputBalance,
    PocketUser,
    ReportEmailLog,
    SubBalance,
)
from budget.services.category_service import create_default_period_categories
from budget.services.monthly_schedule_service import (
    ESTIMATED_FIRST_WINDOW,
    MONTHLY_PREVIOUS,
    NO_ESTIMATE_FIRST_HALF,
    NO_ESTIMATE_SECOND_HALF,
    process_monthly_schedules,
    send_estimated_overview,
    send_previous_month_report,
)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_HOST_USER="test@example.com",
    EMAIL_HOST_PASSWORD="test-password",
)
class MonthlyScheduleTests(TestCase):
    def setUp(self):
        self.user = PocketUser.objects.create(
            name="Test User", email="test@example.com"
        )
        # Previous month (October) for Schedule A.
        self.october = BudgetMonth.objects.create(
            user=self.user, year=2026, month=10, total_money=Decimal("500000")
        )
        create_default_period_categories(self.october)
        # Current month (November) for Schedule B.
        self.november = BudgetMonth.objects.create(
            user=self.user, year=2026, month=11, total_money=Decimal("500000")
        )
        create_default_period_categories(self.november)

    def _add_spending(self, category, day, amount):
        return DailyExpense.objects.create(
            budget_month=self.november,
            category=category,
            expense_date=date(2026, 11, day),
            amount=Decimal(amount),
            note="test",
        )

    # ------------------------------------------------------------------
    # Schedule A — previous-month report on the 1st
    # ------------------------------------------------------------------
    def test_schedule_a_sends_previous_month_on_first(self):
        results = send_previous_month_report(today=date(2026, 11, 1))

        self.assertIn("October 2026 — monthly previous", results["sent"])
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("October 2026", mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, ["test@example.com"])
        self.assertTrue(
            ReportEmailLog.objects.filter(
                budget_month=self.october, report_type=MONTHLY_PREVIOUS
            ).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                owner=self.user,
                actor__isnull=True,
                action="system_email_sent",
                after__email_type="scheduled_previous_month_report",
            ).exists()
        )

    def test_schedule_a_email_uses_all_monthly_input_balances(self):
        InputBalance.objects.create(
            budget_month=self.october,
            category="Freelance",
            amount=Decimal("125000"),
        )
        BudgetMonth.objects.create(
            user=self.user,
            year=2026,
            month=10,
            total_money=Decimal("250000"),
        )

        results = send_previous_month_report(today=date(2026, 11, 1))

        self.assertIn("October 2026 — monthly previous", results["sent"])
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("875,000 MMK", mail.outbox[0].alternatives[0][0])

    def test_schedule_a_not_sent_on_other_days(self):
        # The dispatcher only runs Schedule A on the 1st.
        results = process_monthly_schedules(today=date(2026, 11, 5))
        self.assertEqual(results["sent"], [])
        self.assertEqual(mail.outbox, [])

    def test_schedule_a_no_duplicate_on_second_run(self):
        send_previous_month_report(today=date(2026, 11, 1))
        first_count = len(mail.outbox)

        results = send_previous_month_report(today=date(2026, 11, 1))
        self.assertEqual(results["sent"], [])
        self.assertEqual(len(mail.outbox), first_count)

    def test_schedule_a_force_resends(self):
        send_previous_month_report(today=date(2026, 11, 1))
        first_count = len(mail.outbox)

        results = send_previous_month_report(today=date(2026, 11, 1), force=True)
        self.assertIn("October 2026 — monthly previous", results["sent"])
        self.assertEqual(len(mail.outbox), first_count + 1)


    # ------------------------------------------------------------------
    # Schedule B — estimated balance overview on the 14th (days 1-13)
    # ------------------------------------------------------------------
    def test_schedule_b_includes_all_categories_and_compares_estimates(self):
        no_est = self.november.categories.get(period_index=1)   # estimated_amount == 0
        with_est = self.november.categories.get(period_index=2)

        with_est.estimated_amount = Decimal("100000")
        with_est.save(update_fields=["estimated_amount"])

        self._add_spending(no_est, 5, "30000")
        self._add_spending(with_est, 5, "40000")

        results = send_estimated_overview(today=date(2026, 11, 14))

        self.assertEqual(len(mail.outbox), 1)
        alt_html = mail.outbox[0].alternatives[0][0]
        self.assertIn(no_est.name, alt_html)
        self.assertIn(with_est.name, alt_html)
        self.assertIn("100,000 MMK", alt_html)
        self.assertIn("Under by 60,000 MMK", alt_html)
        self.assertIn("Transactions Included in This Report", alt_html)
        self.assertIn("test", alt_html)
        self.assertIn('src="cid:pmms-logo"', alt_html)
        self.assertIn("November 2026", mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, ["test@example.com"])
        self.assertIn(
            f"November 2026 — Main Balance {self.november.id} — actual spending",
            results["sent"],
        )
        self.assertTrue(
            ReportEmailLog.objects.filter(
                budget_month=self.november, report_type=ESTIMATED_FIRST_WINDOW
            ).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                owner=self.user,
                actor__isnull=True,
                action="system_email_sent",
                after__email_type="scheduled_spending_report",
            ).exists()
        )

    def test_estimate_classification_is_independent_for_each_main_balance(self):
        extra_balance = BudgetMonth.objects.create(
            user=self.user,
            year=2026,
            month=11,
            total_money=Decimal("100000"),
        )
        main_category = self.november.categories.get(period_index=1)
        main_category.estimated_amount = Decimal("30000")
        main_category.save(update_fields=["estimated_amount"])
        self._add_spending(
            main_category, 5, "30000"
        )
        DailyExpense.objects.create(
            budget_month=extra_balance,
            category=extra_balance.categories.get(period_index=1),
            expense_date=date(2026, 11, 6),
            amount=Decimal("20000"),
        )

        budgeted_results = process_monthly_schedules(today=date(2026, 11, 14))
        self.assertEqual(
            budgeted_results["sent"],
            [f"November 2026 — Main Balance {self.november.id} — actual spending"],
        )
        budgeted_html = mail.outbox[0].alternatives[0][0]
        self.assertIn("30,000 MMK", budgeted_html)
        self.assertNotIn("20,000 MMK", budgeted_html)

        zero_estimate_results = process_monthly_schedules(
            today=date(2026, 11, 15)
        )
        self.assertEqual(
            zero_estimate_results["sent"],
            [f"November 2026 — Main Balance {extra_balance.id} — actual spending"],
        )
        zero_estimate_html = mail.outbox[1].alternatives[0][0]
        self.assertIn("20,000 MMK", zero_estimate_html)
        self.assertNotIn("30,000 MMK", zero_estimate_html)

    def test_each_budgeted_main_balance_gets_its_own_email(self):
        extra_balance = BudgetMonth.objects.create(
            user=self.user,
            year=2026,
            month=11,
            total_money=Decimal("100000"),
        )
        primary_category = self.november.categories.get(period_index=1)
        extra_category = extra_balance.categories.get(period_index=1)
        primary_category.estimated_amount = Decimal("30000")
        extra_category.estimated_amount = Decimal("20000")
        primary_category.save(update_fields=["estimated_amount"])
        extra_category.save(update_fields=["estimated_amount"])
        self._add_spending(primary_category, 5, "30000")
        DailyExpense.objects.create(
            budget_month=extra_balance,
            category=extra_category,
            expense_date=date(2026, 11, 6),
            amount=Decimal("20000"),
        )

        results = send_estimated_overview(today=date(2026, 11, 14))

        self.assertEqual(len(results["sent"]), 2)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("30,000 MMK", mail.outbox[0].alternatives[0][0])
        self.assertNotIn("20,000 MMK", mail.outbox[0].alternatives[0][0])
        self.assertIn("20,000 MMK", mail.outbox[1].alternatives[0][0])
        self.assertNotIn("30,000 MMK", mail.outbox[1].alternatives[0][0])

    def test_schedule_b_separates_direct_and_sub_balance_totals(self):
        direct_category = self.november.categories.get(period_index=1)
        sub_balance = SubBalance.objects.create(
            budget_month=self.november,
            name="November Travel",
            balance_amount=Decimal("50000"),
        )
        sub_category = BudgetCategory.objects.create(
            budget_month=self.november,
            sub_balance=sub_balance,
            name="Sub Transport",
            estimated_amount=Decimal("0"),
        )
        direct_category.estimated_amount = Decimal("100000")
        direct_category.save(update_fields=["estimated_amount"])
        self._add_spending(direct_category, 5, "30000")
        DailyExpense.objects.create(
            budget_month=self.november,
            sub_balance=sub_balance,
            category=sub_category,
            expense_date=date(2026, 11, 6),
            amount=Decimal("15000"),
        )

        send_estimated_overview(today=date(2026, 11, 14))

        html = mail.outbox[0].alternatives[0][0]
        self.assertIn(
            f"Main Balance {self.november.id} — Direct Actual Spending", html
        )
        self.assertIn("Sub-Balance Actual Spending", html)
        self.assertIn("Combined Actual Spending", html)
        self.assertIn("November Travel", html)
        self.assertIn("30,000 MMK", html)
        self.assertIn("15,000 MMK", html)
        self.assertIn("45,000 MMK", html)

    def test_schedule_b_first_window_excludes_spending_on_send_day(self):
        no_est = self.november.categories.get(period_index=1)
        no_est.estimated_amount = Decimal("10000")
        no_est.save(update_fields=["estimated_amount"])
        self._add_spending(no_est, 14, "30000")

        results = send_estimated_overview(today=date(2026, 11, 14))
        self.assertEqual(results["sent"], [])
        self.assertEqual(mail.outbox, [])

    def test_schedule_b_second_window_covers_days_14_through_27(self):
        category = self.november.categories.get(period_index=1)
        category.estimated_amount = Decimal("40000")
        category.save(update_fields=["estimated_amount"])
        self._add_spending(category, 13, "10000")
        self._add_spending(category, 14, "25000")
        self._add_spending(category, 27, "15000")
        self._add_spending(category, 28, "5000")

        results = process_monthly_schedules(today=date(2026, 11, 28))

        self.assertEqual(len(results["sent"]), 1)
        html = mail.outbox[0].alternatives[0][0]
        self.assertIn("Days 14-27", html)
        self.assertIn("40,000 MMK", html)
        self.assertIn("2026-11-14", html)
        self.assertIn("2026-11-27", html)
        self.assertNotIn("2026-11-13", html)
        self.assertNotIn("2026-11-28", html)

    def test_zero_estimate_balances_send_on_day_15_and_month_end(self):
        category = self.november.categories.get(period_index=1)
        self._add_spending(category, 5, "30000")

        first_half = process_monthly_schedules(today=date(2026, 11, 15))
        self.assertEqual(
            first_half["sent"],
            [f"November 2026 — Main Balance {self.november.id} — actual spending"],
        )
        self.assertTrue(
            ReportEmailLog.objects.filter(
                budget_month=self.november, report_type=NO_ESTIMATE_FIRST_HALF
            ).exists()
        )

        self._add_spending(category, 20, "15000")
        second_half = process_monthly_schedules(today=date(2026, 11, 30))
        self.assertEqual(
            second_half["sent"],
            [f"November 2026 — Main Balance {self.november.id} — actual spending"],
        )
        self.assertIn("15,000 MMK", mail.outbox[1].alternatives[0][0])
        self.assertTrue(
            ReportEmailLog.objects.filter(
                budget_month=self.november, report_type=NO_ESTIMATE_SECOND_HALF
            ).exists()
        )

    def test_zero_estimate_balance_does_not_send_on_positive_schedule_day(self):
        no_est = self.november.categories.get(period_index=1)
        self._add_spending(no_est, 5, "30000")

        results = process_monthly_schedules(today=date(2026, 11, 14))
        self.assertEqual(results["sent"], [])
        self.assertEqual(mail.outbox, [])

    def test_schedule_b_deduplicates_successful_delivery(self):
        category = self.november.categories.get(period_index=1)
        category.estimated_amount = Decimal("50000")
        category.save(update_fields=["estimated_amount"])
        self._add_spending(category, 5, "30000")

        send_estimated_overview(today=date(2026, 11, 14))
        results = send_estimated_overview(today=date(2026, 11, 14))

        self.assertEqual(results["sent"], [])
        self.assertEqual(len(mail.outbox), 1)

    # ------------------------------------------------------------------
    # Dispatcher independence
    # ------------------------------------------------------------------
    def test_dispatcher_runs_only_schedule_a_on_first(self):
        # Add November spending; its schedules are not due on the 1st.
        no_est = self.november.categories.get(period_index=1)
        self._add_spending(no_est, 5, "30000")

        results = process_monthly_schedules(today=date(2026, 11, 1))

        self.assertIn("October 2026 — monthly previous", results["sent"])
        # Schedule B must NOT have run on the 1st.
        self.assertFalse(
            ReportEmailLog.objects.filter(report_type=NO_ESTIMATE_FIRST_HALF).exists()
        )
        self.assertEqual(len(mail.outbox), 1)

    def test_dispatcher_runs_estimated_schedule_on_fourteenth(self):
        no_est = self.november.categories.get(period_index=1)
        no_est.estimated_amount = Decimal("50000")
        no_est.save(update_fields=["estimated_amount"])
        self._add_spending(no_est, 5, "30000")

        results = process_monthly_schedules(today=date(2026, 11, 14))

        self.assertIn(
            f"November 2026 — Main Balance {self.november.id} — actual spending",
            results["sent"],
        )
        self.assertFalse(
            ReportEmailLog.objects.filter(report_type=MONTHLY_PREVIOUS).exists()
        )
        self.assertEqual(len(mail.outbox), 1)

    def test_dispatcher_runs_both_with_force(self):
        no_est = self.november.categories.get(period_index=1)
        self._add_spending(no_est, 5, "30000")

        results = process_monthly_schedules(today=date(2026, 11, 10), force=True)

        self.assertIn("October 2026 — monthly previous", results["sent"])
        self.assertIn(
            f"November 2026 — Main Balance {self.november.id} — actual spending",
            results["sent"],
        )
        self.assertEqual(len(mail.outbox), 2)
