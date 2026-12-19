"""Django admin configuration for Pocket Money Management System."""

from django.contrib import admin
from django.db.models import Q

from budget.models import (
    AuditEvent,
    Balance,
    BudgetCategory,
    BudgetMonth,
    InputBalance,
    DailyExpense,
    PocketUser,
    ReportEmailLog,
    SubBalance,
    SubBalanceAllocation,
)


@admin.register(Balance)
class BalanceAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "created_at")
    list_filter = ("user",)
    search_fields = ("name", "user__name", "user__email")
    ordering = ("user", "name")


@admin.register(PocketUser)
class PocketUserAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "created_at")
    search_fields = ("name", "email")
    ordering = ("name",)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset.filter(
            Q(auth_user__isnull=True) | Q(auth_user__is_staff=False)
        )


@admin.register(BudgetMonth)
class BudgetMonthAdmin(admin.ModelAdmin):
    list_display = ("user", "month_label", "total_money", "created_at")
    list_filter = ("year", "month", "user")
    search_fields = ("user__name", "user__email")
    ordering = ("-year", "-month")


@admin.register(BudgetCategory)
class BudgetCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "budget_month", "estimated_amount", "period_index")
    list_filter = ("budget_month__user", "budget_month__year", "budget_month__month")
    search_fields = ("name", "budget_month__user__name")
    ordering = ("budget_month", "period_index", "id")


@admin.register(DailyExpense)
class DailyExpenseAdmin(admin.ModelAdmin):
    list_display = ("expense_date", "category", "budget_month", "amount", "note")
    list_filter = ("budget_month__user", "budget_month__year", "budget_month__month")
    search_fields = ("note", "category__name", "budget_month__user__name")
    date_hierarchy = "expense_date"
    ordering = ("-expense_date", "-id")


@admin.register(InputBalance)
class InputBalanceAdmin(admin.ModelAdmin):
    list_display = ("category", "amount", "budget_month", "created_at")
    list_filter = ("budget_month__user", "budget_month__year", "budget_month__month")
    search_fields = ("category", "note", "budget_month__user__name")
    ordering = ("-created_at",)


@admin.register(SubBalance)
class SubBalanceAdmin(admin.ModelAdmin):
    list_display = ("name", "budget_month", "allocation_mode", "balance_amount", "created_at")
    list_filter = ("allocation_mode", "budget_month__user", "budget_month__year")
    search_fields = ("name", "budget_month__user__name", "budget_month__user__email")
    ordering = ("-created_at",)


@admin.register(SubBalanceAllocation)
class SubBalanceAllocationAdmin(admin.ModelAdmin):
    list_display = ("category", "amount", "sub_balance", "created_at")
    list_filter = ("sub_balance__budget_month__user",)
    search_fields = ("category", "sub_balance__name", "sub_balance__budget_month__user__name")
    ordering = ("-created_at",)


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor_name", "actor_role", "action", "object_type", "object_label")
    list_filter = ("actor_role", "action", "object_type", "created_at")
    search_fields = ("actor_name", "owner_name", "owner_email", "object_label")
    ordering = ("-created_at", "-id")
    readonly_fields = tuple(field.name for field in AuditEvent._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ReportEmailLog)
class ReportEmailLogAdmin(admin.ModelAdmin):
    list_display = ("budget_month", "report_type", "sent_at")
    list_filter = ("report_type", "budget_month__user")
    search_fields = ("budget_month__user__name", "budget_month__user__email")
    ordering = ("-sent_at",)
