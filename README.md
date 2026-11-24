# CampusCare V1

Web-Based Campus Asset Reporting and Ticketing System with SMS Integration for **EVSU-OC** (Eastern Visayas State University – Ormoc Campus).

CampusCare V1 provides dedicated portals for students/faculty, maintenance personnel, and administrators to report campus facility/asset issues, automatically route tickets, track resolution progress, and send email/SMS notifications.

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
│   ├── maintenance/        # Maintenance personnel login, password setup & dashboard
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
- **Administrator Portal:** `http://127.0.0.1:5500/admin/login.html`

---

## Running Tests

From the `Backend/` directory:

```bash
PYTHONPATH=. pytest -v
```
