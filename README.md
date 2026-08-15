# LumiRead

An accessibility-focused reading app for dyslexic and visually impaired users:
OCR capture, adjustable reading preferences, text-to-speech, and a 7-subtest
Bangor Dyslexia Test screening — all backed by a real SQLite database.

## Structure

```
lumiread_app/
├── app.py              # Streamlit app + SQLite backend
├── frontend/
│   └── index.html       # Mobile app UI (Streamlit custom component)
├── requirements.txt
└── .gitignore
```

`app.py` declares `frontend/` as a Streamlit custom component. Do not add any
other files to `frontend/` — that whole folder is served over HTTP.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

The SQLite file `dyslexia_app.db` is created automatically on first run in
the same folder as `app.py`. It is intentionally excluded from git via
`.gitignore` — Streamlit Cloud's filesystem is ephemeral, so this database
resets whenever the app restarts or redeploys. For data that needs to
survive restarts in production, swap in an external database (e.g.
Postgres/Supabase) later.

## Deploy

See deployment steps in the project conversation, or:
1. Push this folder to a GitHub repo.
2. Go to [share.streamlit.io](https://share.streamlit.io), sign in with GitHub.
3. New app → select this repo → main file path `app.py` → Deploy.
