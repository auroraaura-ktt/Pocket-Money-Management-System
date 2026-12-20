# Pocket Money Management System

A Django web app to track budget estimates vs actual daily spending, with deficit/surplus reports by category and monthly email summaries.

## Features

- **Total Money** — Set the total amount available for a month
- **Budget Estimates** — Create spending categories with estimated amounts (default 10-day periods + custom categories like Food, Transport, Shopping)
- **Daily Expenses** — Log actual spending each day by category
- **Category Reports** — Compare budget vs actual for each category
- **Monthly Summary** — Compare total spending against your total money (deficit/surplus)
- **Email Reports** — Send the full report to the user's email

## Passkeys

Users can register a passkey from the **Passkeys** link after signing in. Their device performs fingerprint, face, or screen-lock verification; the app stores only the public passkey credential. Password login remains available.

Passkeys require HTTPS in production. Configure `PASSKEY_RP_ID` as the domain only (for example, `your-app.example.com`) and `PASSKEY_ORIGIN` as the exact origin (for example, `https://your-app.example.com`). Apply database migrations during deployment with `python manage.py migrate`.

## Quick Start

```bash
# 1. Create virtual environment (optional)
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS/Linux

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment
copy .env.example .env       # Windows
# cp .env.example .env       # macOS/Linux
# Edit .env with your SMTP credentials for email reports

# 4. Run migrations
python manage.py migrate

# 5. Start the server
python manage.py runserver
```

Open **http://127.0.0.1:8000/** in your browser.

## Vercel Deployment

The project includes `vercel.json` and a serverless Django entrypoint at `api/index.py`.

Set these environment variables in the Vercel project:

- `SECRET_KEY` — A strong random production secret.
- `DATABASE_URL` — A hosted PostgreSQL connection URL. SQLite is only a temporary local fallback on Vercel.
- `ALLOWED_HOSTS` — Optional comma-separated custom domains.
- `CSRF_TRUSTED_ORIGINS` — Optional comma-separated origins, for example `https://your-app.example.com`.
- `SMTP_*` — Optional email configuration.
- `PMMS_ML_MODEL_PATH` — Optional path to the expense category model; defaults to `pmms_ml_model.pkl` in the project root.
- `PMMS_GROUPING_MODEL_PATH` — Category grouping model path; defaults to `pmms_single_group_model_v4.joblib` in the project root. Relative paths are resolved from the project root.
- `PMMS_GROUPING_CONFIDENCE_THRESHOLD` — Confidence required for automatic grouping; defaults to `0.80`. Lower-confidence suggestions require review.

The grouping artifact is packaged for Vercel by `vercel.json`. It was saved with scikit-learn 1.6.1, matching the pinned version in `requirements.txt`; use that dependency version locally and in deployment for consistent model loading.

Deploy from the repository root. Vercel uses `python manage.py collectstatic --noinput` to build static assets and routes requests to the Django WSGI application.

## Usage Flow

1. **Dashboard → Setup** — Register a user (name + email) and create a monthly budget with total money
2. **Dashboard → Budget** — Set estimates for the default 10-day categories (Days 1-10, 11-20, 21-end) and add custom categories (Food, Transport, etc.) with estimates
3. **Dashboard → Daily Expenses** — Record spending each day under the correct category
   - When a note matches the bundled model confidently, the app suggests and selects a matching category already configured for that balance.
4. **Reports** — Select a budget month to view deficit/surplus per category and the full month
5. **Email Report** — Click the email button on the reports page to send the report to the user

## Project Structure

```
├── config/           # Django project settings
├── budget/           # Main app (models, views, services)
│   ├── models.py     # PocketUser, BudgetMonth, BudgetCategory, DailyExpense
│   ├── services/     # Report generation & email
│   └── templates/    # (in templates/budget/)
├── templates/        # HTML templates with Tailwind CSS
├── manage.py
└── requirements.txt
```

## Email Configuration

For Gmail, use an [App Password](https://support.google.com/accounts/answer/185833):

```
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your-email@gmail.com
SMTP_PASSWORD=your-16-char-app-password
SMTP_FROM=your-email@gmail.com
