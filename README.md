# EasySAT

Adaptive Digital SAT prep app built with Python, Streamlit, and Supabase (Postgres + Auth + Edge Functions).

> SAT® and Bluebook™ are trademarks registered by the College Board, which is not affiliated with, and does not endorse, EasySAT. EasySAT hosts only original, blueprint-aligned questions and provides a companion score tracker linking to [College Board Bluebook](https://bluebook.app.collegeboard.org/).

---

## 1. Local Development Setup

**Requirements:** Python `>=3.11`

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

For running tests locally:

```bash
pip install -e .[dev]
python -m pytest -v
```

Configure Streamlit secrets by copying `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`:

```toml
SUPABASE_URL = "https://your-project-ref.supabase.co"
SUPABASE_ANON_KEY = "your-anon-key"
APP_URL = "http://localhost:8501"
```

Start the app:

```bash
streamlit run app.py
```

---

## 2. Supabase Backend Setup

### Database Migration & RLS
Apply `supabase/migrations/0001_initial_schema.sql` in the Supabase SQL Editor (or via Supabase CLI `supabase db push`). This creates:
- Content tables (`questions`, `micro_lessons`, `mock_exams`, `mock_exam_items`) with read-only RLS for authenticated users (`service_role` only for writes).
- User tables (`profiles`, `attempts`, `user_skill_state`, `review_queue`, `mock_attempts`, `score_snapshots`, `bluebook_logs`, `question_flags`) with `auth.uid() = user_id` RLS policies and `ON DELETE CASCADE` on `auth.users(id)`.
- `SECURITY DEFINER` triggers `handle_new_user` (auto-creates `profiles` on sign-up) and `auto_flag_question` (auto-flags questions after `>=3` distinct user flags).

### Authentication Settings
In **Supabase Dashboard -> Authentication**:
1. Keep **Email** sign-in enabled with **Confirm email** turned ON.
2. Set minimum password length to **8** characters (matches UI and `EasySATDB` validation).
3. Enable Auth rate limiting and leaked-password protection (if available on your plan).
4. Under **URL Configuration**, set **Site URL** and **Redirect URLs** to match `APP_URL` (`http://localhost:8501` locally, and your Streamlit Community Cloud URL in production).

### Account Deletion Edge Function
Deploy `supabase/functions/delete-account/index.ts` so authenticated users can permanently delete their `auth.users` account and cascade-delete all study records from **Account Settings**:

```bash
supabase login
supabase link --project-ref <your-project-ref>
supabase functions deploy delete-account
```

---

## 3. Seeding Initial Content (`content/seed/`)

Copy `.env.example` to `.env` (gitignored) and add your Supabase **service_role** key (used strictly on your local machine for CLI publishing — never put it in Streamlit `st.secrets`):

```env
SUPABASE_URL=https://your-project-ref.supabase.co
SUPABASE_SERVICE_ROLE_KEY=your-service-role-key
```

Seed the 30 micro-lessons, 48 starter drills, and 36-item smoke-test mock exam:

```bash
python -m tools.content_pipeline seed
```

---

## 4. Adding Questions & Full 147-Item Mocks ($0 Gemini Pro Workflow)

The offline CLI (`tools/content_pipeline/`) uses your existing Gemini Pro chat with **$0 runtime or authoring API cost** and zero app code changes:

1. **Generate an authoring prompt:**
   ```bash
   python -m tools.content_pipeline prompt-author \
     --pool drill --section math --domain algebra \
     --sub-skill linear_eq_one_var --band 5 --format mcq --count 5 \
     --out draft_prompt.txt
   ```
   Paste `draft_prompt.txt` into Gemini Pro and save the JSON array as `draft.json`.

2. **Generate a blind-verification prompt (strips answers, explanations, and trap tags):**
   ```bash
   python -m tools.content_pipeline prompt-verify draft.json --out verify_prompt.txt
   ```
   Paste `verify_prompt.txt` into a **fresh** Gemini Pro chat and save its JSON response as `blind_answers.json`.

3. **Validate schema, SPR grid limits, duplicates, and blind-verifier agreement:**
   ```bash
   python -m tools.content_pipeline validate draft.json \
     --blind-answers blind_answers.json \
     --existing content/seed/starter_drills.json \
     --out verified.json
   ```

4. **Publish directly to Supabase:**
   ```bash
   python -m tools.content_pipeline publish verified.json
   ```
   - Supports `--kind auto|drills|mock|micro-lessons`.
   - To add a full 98-question (147-item) 2-module adaptive mock exam, author `--pool mock` items across `rw` (`m1`, `m2_easy`, `m2_hard` — 27 items each) and `math` (`m1`, `m2_easy`, `m2_hard` — 22 items each), bundle them into a JSON file matching `content/seed/smoke_mock.json` (`mock_exam`, `questions`, `items`), and run `python -m tools.content_pipeline publish my_full_mock.json --kind mock`.

---

## 5. Deploying to Streamlit Community Cloud

1. Push the repository to GitHub (`.streamlit/secrets.toml` and `.env` are gitignored).
2. Create a new Streamlit Community Cloud app pointing to `app.py`.
3. In **App Settings -> Secrets**, add:
   ```toml
   SUPABASE_URL = "https://your-project-ref.supabase.co"
   SUPABASE_ANON_KEY = "your-anon-key"
   APP_URL = "https://your-app.streamlit.app"
   ```
4. Never place `SUPABASE_SERVICE_ROLE_KEY` in `st.secrets`.
5. Update **Site URL** and **Redirect URLs** in Supabase Auth to `https://your-app.streamlit.app`.
