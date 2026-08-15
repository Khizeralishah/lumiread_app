import json
import os
import sqlite3
import hashlib
import streamlit as st
import pandas as pd
import streamlit.components.v1 as components

DB_NAME = "dyslexia_app.db"

# The mobile app UI lives in frontend/index.html and talks back to Python
# through the real Streamlit v1 custom-component protocol (componentReady /
# setComponentValue / setFrameHeight, all implemented in that file's JS).
# `path` must point at a folder that contains ONLY what's safe to serve over
# HTTP — never the app's own directory, since that also holds app.py and the
# sqlite database file.
_FRONTEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend")
_lumiread_component = components.declare_component(
    "lumiread_app",
    path=_FRONTEND_DIR,
)


def lumiread_app(state, key=None):
    """Mount the LumiRead mobile UI and return the last event dict it sent."""
    return _lumiread_component(state=state, key=key, default=None)


def get_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db():
    conn = get_connection()
    cur = conn.cursor()

    cur.executescript("""
    CREATE TABLE IF NOT EXISTS Users (
        user_id INTEGER PRIMARY KEY AUTOINCREMENT,
        full_name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS ReadingPreferences (
        preference_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL UNIQUE,
        font_family TEXT DEFAULT "'Atkinson Hyperlegible', sans-serif",
        font_size INTEGER CHECK (font_size >= 14 AND font_size <= 48),
        line_spacing REAL CHECK (line_spacing >= 1.0 AND line_spacing <= 3.0),
        letter_spacing REAL DEFAULT 0,
        background_color TEXT DEFAULT '#FDE9A8',
        text_color TEXT DEFAULT '#221E38',
        dark_mode INTEGER DEFAULT 0,
        FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS Assessment (
        assessment_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        q1 REAL DEFAULT 0,
        q2 REAL DEFAULT 0,
        q3 REAL DEFAULT 0,
        q4 REAL DEFAULT 0,
        q5 REAL DEFAULT 0,
        q6 REAL DEFAULT 0,
        q7 REAL DEFAULT 0,
        score REAL CHECK (score >= 0 AND score <= 7),
        intensity TEXT DEFAULT 'No signs found',
        assessed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS ScannedDocuments (
        document_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        original_title TEXT NOT NULL,
        extracted_text TEXT NOT NULL,
        scanned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
    );
    """)

    # Migrate older databases by adding newly introduced columns
    cur.execute("PRAGMA table_info(ReadingPreferences)")
    existing_columns = {row[1] for row in cur.fetchall()}

    if "letter_spacing" not in existing_columns:
        cur.execute("""
            ALTER TABLE ReadingPreferences
            ADD COLUMN letter_spacing REAL DEFAULT 0
        """)

    # The 7 subtests of the Bangor Dyslexia Test protocol used by the app:
    # q1 Left-Right Orientation, q2 Polysyllable Repetition, q3 Subtraction,
    # q4 Times Tables, q5 Months Forwards & Reversed, q6 Digits Forwards & Reversed,
    # q7 b/d Confusion & Family History. Each is scored 0 / 0.5 / 1.0, max total 7.0.

    cur.execute("DROP VIEW IF EXISTS UserAssessmentSummary")
    cur.execute("""
    CREATE VIEW UserAssessmentSummary AS
    SELECT
        u.user_id,
        u.full_name,
        u.email,
        COALESCE((
            SELECT a.score FROM Assessment a
            WHERE a.user_id = u.user_id
            ORDER BY a.assessed_at DESC, a.assessment_id DESC LIMIT 1
        ), 0) AS latest_score,
        COALESCE((
            SELECT a.intensity FROM Assessment a
            WHERE a.user_id = u.user_id
            ORDER BY a.assessed_at DESC, a.assessment_id DESC LIMIT 1
        ), 'Unassessed') AS current_intensity,
        (SELECT COUNT(*) FROM ScannedDocuments d WHERE d.user_id = u.user_id) AS total_documents_scanned,
        (
            SELECT a.assessed_at FROM Assessment a
            WHERE a.user_id = u.user_id
            ORDER BY a.assessed_at DESC, a.assessment_id DESC LIMIT 1
        ) AS last_assessment_date
    FROM Users u
    """)

    # Mirrors the severity bands used on the Results screen and the Profile
    # screen's "Dyslexia screening" card: Strong signs / Moderate signs get
    # switched to OpenDyslexic with more generous size and line spacing.
    cur.execute("DROP TRIGGER IF EXISTS trigger_auto_adjust_reading")
    cur.execute("""
    CREATE TRIGGER trigger_auto_adjust_reading
    AFTER INSERT ON Assessment
    FOR EACH ROW
    BEGIN
        UPDATE ReadingPreferences
        SET
            font_family = CASE
                WHEN NEW.intensity IN ('Strong signs', 'Moderate signs') THEN "'OpenDyslexic', sans-serif"
                ELSE "'Atkinson Hyperlegible', sans-serif"
            END,
            font_size = CASE
                WHEN NEW.intensity = 'Strong signs' THEN 24
                WHEN NEW.intensity = 'Moderate signs' THEN 22
                ELSE 20
            END,
            line_spacing = CASE
                WHEN NEW.intensity = 'Strong signs' THEN 2.0
                WHEN NEW.intensity = 'Moderate signs' THEN 1.8
                ELSE 1.5
            END
        WHERE user_id = NEW.user_id;
    END;
    """)

    cur.execute("""
    INSERT OR IGNORE INTO ReadingPreferences
        (user_id, font_family, font_size, line_spacing, letter_spacing, background_color, text_color, dark_mode)
    SELECT user_id, "'Atkinson Hyperlegible', sans-serif", 20, 1.7, 0, '#FDE9A8', '#221E38', 0
    FROM Users
    WHERE user_id NOT IN (SELECT user_id FROM ReadingPreferences)
    """)

    conn.commit()
    conn.close()


def register_or_get_user(full_name, email):
    """Looks a user up by email, creating them if they don't exist yet.

    Returns (user_id, message, is_new_user). is_new_user is what decides
    whether the frontend routes into the Bangor assessment right after
    this call, so it must reflect the DB truth, not a client-side guess.
    """
    full_name = (full_name or "Guest").strip() or "Guest"
    email = (email or "").strip().lower()
    if not email:
        return None, "Email is required.", False

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT user_id FROM Users WHERE email = ?", (email,))
        row = cur.fetchone()
        if row:
            return row[0], "Welcome back!", False

        cur.execute(
            "INSERT INTO Users (full_name, email) VALUES (?, ?)",
            (full_name, email),
        )
        user_id = cur.lastrowid
        cur.execute("""
            INSERT INTO ReadingPreferences
            (user_id, font_family, font_size, line_spacing, letter_spacing, background_color, text_color, dark_mode)
            VALUES (?, "'Atkinson Hyperlegible', sans-serif", 20, 1.7, 0, '#FDE9A8', '#221E38', 0)
        """, (user_id,))
        conn.commit()
        return user_id, "Account created!", True
    except sqlite3.IntegrityError:
        conn.rollback()
        cur.execute("SELECT user_id FROM Users WHERE email = ?", (email,))
        row = cur.fetchone()
        return (row[0], "Welcome back!", False) if row else (None, "Database error.", False)
    finally:
        conn.close()


def save_assessment(user_id, q1, q2, q3, q4, q5, q6, q7, score, intensity):
    conn = get_connection()
    conn.execute("""
        INSERT INTO Assessment
        (user_id, q1, q2, q3, q4, q5, q6, q7, score, intensity)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (user_id, q1, q2, q3, q4, q5, q6, q7, score, intensity))
    conn.commit()
    conn.close()


def save_scanned_doc(user_id, title, text):
    conn = get_connection()
    conn.execute("""
        INSERT INTO ScannedDocuments
        (user_id, original_title, extracted_text)
        VALUES (?, ?, ?)
    """, (user_id, title, text))
    conn.commit()
    conn.close()


def update_reading_preferences(user_id, font_family, font_size, line_spacing, letter_spacing, background_color, text_color, dark_mode):
    conn = get_connection()
    conn.execute("""
        UPDATE ReadingPreferences
        SET font_family=?, font_size=?, line_spacing=?, letter_spacing=?, background_color=?, text_color=?, dark_mode=?
        WHERE user_id=?
    """, (font_family, font_size, line_spacing, letter_spacing, background_color, text_color, int(dark_mode), user_id))
    conn.commit()
    conn.close()


def get_user_state(user_id):
    if not user_id:
        return {"preferences": None, "assessment": None, "history": []}

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT font_family, font_size, line_spacing, letter_spacing, background_color, text_color, dark_mode
        FROM ReadingPreferences WHERE user_id=?
    """, (user_id,))
    p = cur.fetchone()

    cur.execute("""
        SELECT q1, q2, q3, q4, q5, q6, q7, score, intensity, assessed_at
        FROM Assessment
        WHERE user_id=?
        ORDER BY assessed_at DESC, assessment_id DESC
        LIMIT 1
    """, (user_id,))
    a = cur.fetchone()

    cur.execute("""
        SELECT document_id, original_title, extracted_text, scanned_at
        FROM ScannedDocuments
        WHERE user_id=?
        ORDER BY scanned_at DESC, document_id DESC
        LIMIT 30
    """, (user_id,))
    docs = cur.fetchall()
    conn.close()

    return {
        "preferences": (
            {
                "font_family": p[0],
                "font_size": p[1],
                "line_spacing": p[2],
                "letter_spacing": p[3],
                "background_color": p[4],
                "text_color": p[5],
                "dark_mode": p[6],
            } if p else None
        ),
        "assessment": (
            {
                "q1": a[0], "q2": a[1], "q3": a[2], "q4": a[3], "q5": a[4], "q6": a[5], "q7": a[6],
                "score": a[7], "intensity": a[8], "assessed_at": a[9],
            } if a else None
        ),
        "history": [
            {
                "id": d[0],
                "title": d[1],
                "full_text": d[2],
                "text": d[2][:100] + ("..." if len(d[2]) > 100 else ""),
                "date": d[3],
            }
            for d in docs
        ],
    }


def build_frontend_state():
    uid = st.session_state.get("user_id")
    state = get_user_state(uid)
    assessment = state["assessment"]

    user = {
        "loggedIn": bool(uid),
        "name": st.session_state.get("user_name", "Guest"),
        "email": st.session_state.get("user_email", "Not logged in"),
        "assessment": (
            {
                "score": assessment["score"],
                "intensity": assessment["intensity"],
                "date": assessment["assessed_at"],
            } if assessment else None
        ),
    }

    return {
        "user": user,
        "preferences": state["preferences"],
        "history": state["history"],
        "current_screen": st.session_state.get("current_screen", "login"),
    }


def event_fingerprint(data):
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def process_event(data):
    if not isinstance(data, dict) or not data.get("type"):
        return

    fp = event_fingerprint(data)
    if st.session_state.get("last_event_fingerprint") == fp:
        return
    st.session_state["last_event_fingerprint"] = fp

    event_type = data["type"]

    # Every event carries the screen the user was on when it fired, so a
    # normal rerun lands them back where they were. REGISTER_USER and
    # LOGOUT_USER are special cases handled explicitly below, since the
    # backend (not the client) decides where those two should land.
    if data.get("current_screen") and event_type not in ("REGISTER_USER", "LOGOUT_USER"):
        st.session_state["current_screen"] = data["current_screen"]

    if event_type == "REGISTER_USER":
        uid, msg, is_new = register_or_get_user(
            data.get("name"),
            data.get("email")
        )

        if uid:
            st.session_state["user_id"] = uid
            st.session_state["user_name"] = data.get("name") or "User"
            st.session_state["user_email"] = data.get("email") or ""
            st.session_state["current_screen"] = "assessment-intro" if is_new else "home"
            st.toast(f"✅ {msg}")

            # Refresh the frontend with the newly logged-in user
            st.rerun()

        else:
            st.toast(f"❌ {msg}")

    elif event_type == "LOGOUT_USER":
        st.session_state["user_id"] = None
        st.session_state["user_name"] = "Guest"
        st.session_state["user_email"] = "Not logged in"
        st.session_state["current_screen"] = "login"

    elif event_type == "SUBMIT_ASSESSMENT":
        uid = st.session_state.get("user_id")
        if not uid:
            st.toast("Assessment shown, but log in to save it.")
            return
        save_assessment(
            uid,
            float(data.get("q1", 0)),
            float(data.get("q2", 0)),
            float(data.get("q3", 0)),
            float(data.get("q4", 0)),
            float(data.get("q5", 0)),
            float(data.get("q6", 0)),
            float(data.get("q7", 0)),
            float(data.get("score", 0)),
            data.get("intensity", "No signs found"),
        )
        st.toast("✅ Assessment saved.")

    elif event_type == "SAVE_DOCUMENT":
        uid = st.session_state.get("user_id")
        if not uid:
            st.toast("Log in to save scanned documents.")
            return
        text = (data.get("text") or "").strip()
        if text:
            save_scanned_doc(uid, data.get("title", "Untitled"), text)
            st.toast("✅ Document saved.")

    elif event_type == "SAVE_PREFERENCES":
        uid = st.session_state.get("user_id")
        if not uid:
            return
        update_reading_preferences(
            uid,
            data.get("font_family", "'Atkinson Hyperlegible', sans-serif"),
            int(data.get("font_size", 20)),
            float(data.get("line_spacing", 1.7)),
            float(data.get("letter_spacing", 0)),
            data.get("background_color", "#FDE9A8"),
            data.get("text_color", "#221E38"),
            int(data.get("dark_mode", 0)),
        )


st.set_page_config(
    page_title="LumiRead — Dyslexia Platform",
    page_icon="📖",
    layout="wide",
    initial_sidebar_state="expanded",
)

init_db()

if "user_id" not in st.session_state:
    st.session_state.user_id = None
    st.session_state.user_name = "Guest"
    st.session_state.user_email = "Not logged in"
    st.session_state.current_screen = "login"
    st.session_state.last_event_fingerprint = None

st.sidebar.title("⚡ LumiRead Control Panel")
mode = st.sidebar.radio(
    "Navigation",
    ["📱 Interactive Mobile App Interface", "📊 Real-Time SQLite Database Admin"],
)

if st.session_state.user_id:
    st.sidebar.success(f"Signed in as {st.session_state.user_name}")
    if st.sidebar.button("Log out"):
        process_event({"type": "LOGOUT_USER", "current_screen": "login"})
        st.rerun()
else:
    st.sidebar.info("Guest — sign up inside the app to start saving data.")

if mode == "📱 Interactive Mobile App Interface":
    st.markdown("""
    <style>
    [data-testid="stAppViewContainer"] > .main { padding-top: 0.5rem; }
    [data-testid="stHeader"] { background: transparent; }
    </style>
    """, unsafe_allow_html=True)

    component_value = lumiread_app(build_frontend_state(), key="lumiread_app")

    if component_value:
        try:
            if isinstance(component_value, str):
                data = json.loads(component_value)
            else:
                data = component_value

            process_event(data)

        except Exception as exc:
            st.error(f"LumiRead event error: {exc}")

else:
    st.title("📊 Live Database Management & Analytics")

    conn = get_connection()

    st.subheader("1. User Summary View (`UserAssessmentSummary`)")
    st.dataframe(
        pd.read_sql_query("SELECT * FROM UserAssessmentSummary", conn),
        use_container_width=True,
    )

    col1, col2 = st.columns(2)
    with col1:
        st.subheader("2. All Registered Users")
        st.dataframe(
            pd.read_sql_query("SELECT * FROM Users ORDER BY user_id DESC", conn),
            use_container_width=True,
        )

    with col2:
        st.subheader("3. Trigger-Adjusted Reading Preferences")
        st.dataframe(
            pd.read_sql_query("SELECT * FROM ReadingPreferences ORDER BY user_id", conn),
            use_container_width=True,
        )

    st.subheader("4. Scanned Documents Log")
    st.dataframe(
        pd.read_sql_query(
            "SELECT * FROM ScannedDocuments ORDER BY scanned_at DESC",
            conn,
        ),
        use_container_width=True,
    )

    st.subheader("5. Assessment History (7 Bangor subtests: q1 left-right, q2 polysyllables, q3 subtraction, q4 times tables, q5 months, q6 digits, q7 b/d + family)")
    st.dataframe(
        pd.read_sql_query(
            "SELECT * FROM Assessment ORDER BY assessed_at DESC, assessment_id DESC",
            conn,
        ),
        use_container_width=True,
    )

    conn.close()
