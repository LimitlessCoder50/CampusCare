# CampusCare V1

Web-Based Campus Asset Reporting and Ticketing System with SMS Integration for **EVSU-OC** (Eastern Visayas State University – Ormoc Campus).

CampusCare V1 provides dedicated portals for students/faculty, maintenance personnel, Supply Office, Budget Office, and administrators to report campus facility/asset issues, automatically route tickets, manage spare parts/assets/budgets, track resolution progress, and send email/SMS notifications.

---

## Tech Stack

- **Backend:** Python, FastAPI, Pydantic v2, Uvicorn
- **Database, Auth & Storage:** Supabase (PostgreSQL with Row-Level Security, Supabase Auth + Google OAuth, Supabase Storage)
- **Frontend:** Vanilla HTML, CSS, and ES Modules (`Frontend/`)
- **Notifications:** Pluggable Email (`console`, `gmail_smtp`) and SMS (`mock`, `semaphore`, `philsms`, `iprog`) providers
- **Testing:** `pytest`

---

## Project Structure

```text
CampusCare V1/
├── Backend/
│   ├── app/
│   │   ├── core/           # Config, security, dependencies, exceptions, Supabase client
│   │   ├── providers/      # Pluggable email, SMS, and storage/image providers
│   │   ├── repositories/   # Data access layer
│   │   ├── routers/        # FastAPI route handlers (/api/v1/*)
│   │   ├── schemas/        # Pydantic request/response models
│   │   ├── services/       # Business logic, routing, audit, notifications
│   │   └── main.py         # FastAPI app factory
│   ├── sql/                # Supabase schema, RLS policies, and seed data
│   ├── tests/              # Automated pytest suite
│   ├── .env.example        # Environment variable template
│   └── requirements.txt    # Python dependencies
├── Frontend/
│   ├── admin/              # Administrator login & dashboard
│   ├── budget-office/      # Budget Office login, password setup & dashboard
│   ├── maintenance/        # Maintenance personnel login, password setup & dashboard
│   ├── supply-office/      # Supply Office login, password setup & dashboard
│   ├── users/              # Student / Faculty login & dashboard
│   ├── css/                # Design tokens and portal stylesheets
│   ├── js/                 # Core HTTP/session helpers, services, and page scripts
│   ├── Illustration/       # Portal illustrations
│   ├── image/              # Static images
│   ├── index.html          # Entry redirect to user portal
│   └── reset-password.html # Password reset page
└── .gitignore
```

---

## Prerequisites

- **Python 3.11+**
- A **Supabase** project (for PostgreSQL, Authentication, and Storage)

---

## Getting Started

### 1. Clone the Repository

```bash
git clone <your-repo-url>
cd "CampusCare V1"
```

### 2. Supabase Setup

1. Open your Supabase project's **SQL Editor** and run the scripts in `Backend/sql/` in order:
   1. `Backend/sql/01_schema.sql`
   2. `Backend/sql/02_rls_policies.sql`
   3. `Backend/sql/03_seed_data.sql`
   - *(Upgrading an existing database? Run `Backend/sql/04_supply_budget_expansion.sql` instead of re-running `01`–`03`, `Backend/sql/05_supply_office_ordering.sql` for Supply Office ordering, `Backend/sql/06_asset_arrival_fields.sql` for asset brand & seller contact fields, `Backend/sql/07_parts_claim_confirmation.sql` for Maintenance claim confirmation, `Backend/sql/08_optional_asset_department.sql` for optional asset department registration, `Backend/sql/09_supply_direct_requests.sql` for standalone Supply Office stock/asset requests, and `Backend/sql/10_optional_asset_location.sql` for optional asset building & room.)*
2. In **Authentication -> Providers -> Google**, enable Google OAuth and add `http://127.0.0.1:5500/users/login.html` (or your frontend origin) to **Redirect URLs**.
3. Create your initial Admin user in **Authentication -> Users**, then run the `INSERT INTO public.admins ...` snippet at the bottom of `Backend/sql/03_seed_data.sql`.

### 3. Backend Setup & Environment

```bash
cd Backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `Backend/.env` and configure:
- `APP_SECRET_KEY` — long random secret string (at least 32 characters)
- `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`
- `EMAIL_PROVIDER` — `console` (prints OTPs/links to terminal) or `gmail_smtp` (requires `SMTP_USER` and a 16-character Gmail App Password)
- `SMS_PROVIDER` — `mock` for local development, or `semaphore` / `philsms` / `iprog` with `SMS_API_KEY`

### 4. Run the Application

**Terminal 1 — Backend API** (from `Backend/`):

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- API Base: `http://127.0.0.1:8000/api/v1`
- Interactive Swagger Docs: `http://127.0.0.1:8000/docs`

**Terminal 2 — Frontend Server** (from `Frontend/`):

```bash
python3 -m http.server 5500 --bind 127.0.0.1
```

*(Or serve the `Frontend/` directory with VS Code Live Server on port `5500`.)*

Open any portal using `127.0.0.1` so Google OAuth matches your Supabase Redirect URL:
- **Student / Faculty Portal:** `http://127.0.0.1:5500/` (redirects to `/users/login.html`)
- **Maintenance Personnel Portal:** `http://127.0.0.1:5500/maintenance/login.html`
- **Supply Office Portal:** `http://127.0.0.1:5500/supply-office/login.html`
- **Budget Office Portal:** `http://127.0.0.1:5500/budget-office/login.html`
- **Administrator Portal:** `http://127.0.0.1:5500/admin/login.html`

> **Onboarding Supply & Budget Office Staff:** Just like Maintenance personnel, Supply Office and Budget Office accounts do not have public self-registration. Sign in to the **Administrator Portal** (`http://127.0.0.1:5500/admin/login.html`), open **Users → Invite Staff**, select `Supply Office` or `Budget Office`, and enter the staff email. Open the activation link sent to their email (or printed in the backend terminal when `EMAIL_PROVIDER=console`) to set their password at `/supply-office/setup-password.html` or `/budget-office/setup-password.html`.
>
> **Procurement Workflow:** Maintenance submits parts or replacement requests to the **Supply Office**. If an item requires department funds, Supply Office escalates the quotation to the **Budget Office**, which approves or declines based on remaining department budget. Once budget is approved, **Supply Office** places the order, records delivery arrival, and issues the item to Maintenance.

---

## Running Tests

From the `Backend/` directory:

```bash
PYTHONPATH=. pytest -v
```

---

## Temporary Development Test Accounts (Supply & Budget Offices)

For local testing without creating extra Gmail accounts, seed these two temporary accounts directly in Supabase:

| Portal | Login URL | Email | Temporary Password |
|---|---|---|---|
| **Supply Office** | `http://127.0.0.1:5500/supply-office/login.html` | `supply.test@evsu.edu.ph` | `SupplyTest@2026` |
| **Budget Office** | `http://127.0.0.1:5500/budget-office/login.html` | `budget.test@evsu.edu.ph` | `BudgetTest@2026` |

### Quick Supabase Setup

1. In Supabase Dashboard → **Authentication → Users → Add user → Create new user**, add both emails above with **Auto Confirm User** turned **ON** (no real inbox needed).
2. Run this in the Supabase **SQL Editor** to register them in `public.supply_office_personnel` and `public.budget_office_personnel`:

```sql
INSERT INTO public.supply_office_personnel (id, first_name, middle_name, last_name, email, is_active)
SELECT id, 'Supply', NULL, 'Officer', email, TRUE
FROM auth.users
WHERE lower(email) = 'supply.test@evsu.edu.ph'
ON CONFLICT (email) DO NOTHING;

INSERT INTO public.budget_office_personnel (id, first_name, middle_name, last_name, email, is_active)
SELECT id, 'Budget', NULL, 'Officer', email, TRUE
FROM auth.users
WHERE lower(email) = 'budget.test@evsu.edu.ph'
ON CONFLICT (email) DO NOTHING;
```

> **Tip:** To test Admin invite emails without new Gmail accounts, you can also use Gmail `+` aliases like `yourname+supply@gmail.com` or `yourname+budget@gmail.com` — they deliver straight to your existing `yourname@gmail.com` inbox.
