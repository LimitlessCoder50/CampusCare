# CampusCare V1 — Backend (FastAPI + Supabase)

Modular **Router -> Service -> Repository -> Pluggable Provider** backend for the EVSU-OC Web-Based Campus Asset Reporting and Ticketing System.

## Quick Start

1. **Supabase Database Setup:**
   - Open your Supabase project's **SQL Editor** and run in order:
     1. `sql/01_schema.sql`
     2. `sql/02_rls_policies.sql`
     3. `sql/03_seed_data.sql`
   - In **Authentication -> Providers -> Google**, enable Google OAuth and add `http://127.0.0.1:5500/users/login.html` (or your frontend origin) to Redirect URLs.
   - Create your first Admin user in **Authentication -> Users**, then run the `INSERT INTO public.admins ...` snippet at the bottom of `sql/03_seed_data.sql`.

2. **Environment File:**
   ```bash
   cp .env.example .env
   ```
   Fill in `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, and for real email OTP/invite/reset delivery set `EMAIL_PROVIDER=gmail_smtp` with your `SMTP_USER` and 16-character Gmail App Password.

3. **Run Backend Server (Terminal 1 — from `CampusCare V1/` root):**
   ```bash
   cd Backend && uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
   ```
   - Backend API: `http://127.0.0.1:8000`
   - Swagger API Docs: `http://127.0.0.1:8000/docs`

4. **Run Frontend Server (Terminal 2 — from `CampusCare V1/` root):**
   ```bash
   cd Frontend && python3 -m http.server 5500 --bind 127.0.0.1
   ```
   *(Or use VS Code **Live Server** on port `5500` serving the `Frontend/` folder.)*

   Open any portal in your browser using `127.0.0.1` (keep `127.0.0.1` instead of `localhost` so Google OAuth matches your Supabase Redirect URL):
   - **Student / Faculty Portal:** `http://127.0.0.1:5500/` (redirects to `/users/login.html`)
   - **Maintenance Personnel Portal:** `http://127.0.0.1:5500/maintenance/login.html`
   - **Administrator Portal:** `http://127.0.0.1:5500/admin/login.html`

5. **Run Automated Tests (from `Backend/`):**
   ```bash
   PYTHONPATH=. pytest -v
   ```

