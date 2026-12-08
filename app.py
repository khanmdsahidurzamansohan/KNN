import os
import time
import sqlite3
from functools import wraps

from flask import (
    Flask, render_template, request, jsonify,
    redirect, url_for, session, flash
)
from flask_socketio import SocketIO, emit, join_room
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv

# Load settings from .env
load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY")

if not app.secret_key:
    raise RuntimeError("FLASK_SECRET_KEY is missing!")


# === Google OAuth Credentials ===
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET")

def current_user_language(user_id):
    return session.get("user_language", "en")
if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
    print("WARNING: Google OAuth credentials are missing!")

from authlib.integrations.flask_client import OAuth

# Google OAuth Configuration
oauth = OAuth(app)

google = oauth.register(
    name="google",
    client_id=GOOGLE_CLIENT_ID,
    client_secret=GOOGLE_CLIENT_SECRET,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={
        "scope": "openid email profile"
    }
)

def current_user_language(user_id):
    return session.get("user_language", "en")



@app.route('/auth/google')
def google_login():
    redirect_uri = url_for('google_callback', _external=True)
    return google.authorize_redirect(redirect_uri)


@app.route('/auth/google/callback')
def google_callback():
    try:
        token = google.authorize_access_token()

        user_info = token.get('userinfo')

        if not user_info:
            user_info = google.get(
                'https://www.googleapis.com/oauth2/v3/userinfo'
            ).json()

        # Get Google account information
        user_email = (user_info.get('email') or '').strip().lower()
        user_name = user_info.get('name') or 'Google User'
        user_pic = user_info.get('picture')

        if not user_email:
            raise Exception("Google email not found.")

        # Find or create user in SQLite database
        with db() as con:

            user = con.execute(
                "SELECT id FROM users WHERE LOWER(email) = ?",
                (user_email,)
            ).fetchone()

            if not user:
                con.execute(
                    """
                    INSERT INTO users
                    (name, email, password_hash, profile_pic)
                    VALUES (?, ?, ?, ?)
                    """,
                    (user_name, user_email, "GOOGLE_AUTH", user_pic)
                )
                con.commit()

            else:
                con.execute(
                    """
                    UPDATE users
                    SET profile_pic = ?, name = ?
                    WHERE LOWER(email) = ?
                    """,
                    (user_pic, user_name, user_email)
                )
                con.commit()

            # Get actual SQLite user ID
            db_user = con.execute(
                "SELECT id FROM users WHERE LOWER(email) = ?",
                (user_email,)
            ).fetchone()

        if not db_user:
            raise Exception("User not found in database.")

        # Clear old Google session ID
        session.clear()
        session.permanent = True

        # Set actual SQLite user ID
        session['user_id'] = int(db_user['id'])
        session['user_email'] = user_email
        session['user_name'] = user_name
        session['user_pic'] = user_pic

        # GOOGLE LOGIN DEBUG
        print("\n===== GOOGLE LOGIN DEBUG =====")
        print("Google Email:", session.get('user_email'))
        print("SQLite User ID:", repr(session.get('user_id')))
        print("================================\n")

        flash(
            f"Welcome, {user_name}! You have been logged in successfully.",
            "success"
        )

        return redirect(url_for('home'))

    except Exception as e:
        print("GOOGLE OAUTH ERROR:", str(e))
        flash(f"Login failed: {str(e)}", "danger")
        return redirect(url_for('login'))


SUPPORTED_LANGUAGES = {
    "bn": "Bangla",
    "en": "English",
    "ko": "Korean"
}


socketio = SocketIO(app, cors_allowed_origins="*")


DB_PATH = os.path.join(
    os.path.dirname(__file__),
    "knn.db"
)


# ---------------- DATABASE ----------------

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as con:
        con.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            profile_pic TEXT
        );
        """)

        con.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user1_id INTEGER NOT NULL,
            user2_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user1_id) REFERENCES users (id),
            FOREIGN KEY (user2_id) REFERENCES users (id),
            UNIQUE(user1_id, user2_id)
        );
        """)

        con.execute("""
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            sender_id INTEGER NOT NULL,
            original_text TEXT NOT NULL,
            source_language TEXT NOT NULL,
            translated_text TEXT,
            target_language TEXT NOT NULL,
            translation_status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (conversation_id) REFERENCES conversations (id),
            FOREIGN KEY (sender_id) REFERENCES users (id)
        );
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                feature TEXT NOT NULL,
                source_text TEXT NOT NULL,
                result_text TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id)
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS favorites (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                source_text TEXT NOT NULL,
                result_text TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id)
            )
        """)


init_db()


# ---------------- LOGIN PROTECTION ----------------

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            if request.path.startswith("/api/"):
                return jsonify({
                    "error": "Please log in first."
                }), 401

            return redirect(url_for("login"))

        return fn(*args, **kwargs)

    return wrapper


@app.context_processor
def inject_user():
    return {
        "current_user": session.get("user_name")
    }


# ---------------- HOME PAGE ----------------

@app.route("/")
def home():
    return render_template("index.html")


# ---------------- LOGIN PAGE ----------------

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        with db() as con:
            user = con.execute(
                "SELECT * FROM users WHERE email = ?",
                (email,)
            ).fetchone()

        if user and check_password_hash(
            user["password_hash"], password
        ):
            session.update({
                "user_id": user["id"],
                "user_name": user["name"],
                "user_email": user["email"]
            })

            return redirect(url_for("dashboard"))

        flash("Email or password is incorrect.", "error")

    return render_template("login.html")


# ---------------- REGISTER PAGE ----------------

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not name or not email or len(password) < 8:
            flash(
                "Enter your name and email. "
                "Password must be at least 8 characters.",
                "error"
            )
            return render_template("register.html")

        try:
            with db() as con:
                con.execute(
                    """
                    INSERT INTO users (name, email, password_hash)
                    VALUES (?, ?, ?)
                    """,
                    (
                        name,
                        email,
                        generate_password_hash(password)
                    )
                )

            flash("Account created. Please log in.", "success")
            return redirect(url_for("login"))

        except sqlite3.IntegrityError:
            flash("That email already has an account.", "error")

    return render_template("register.html")


# ---------------- LOGOUT ----------------

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


# ---------------- DASHBOARD ----------------

@app.route("/dashboard")
@login_required
def dashboard():
    with db() as con:
        count = con.execute(
            "SELECT COUNT(*) FROM history WHERE user_id = ?",
            (session["user_id"],)
        ).fetchone()[0]

        fav_count = con.execute(
            "SELECT COUNT(*) FROM favorites WHERE user_id = ?",
            (session["user_id"],)
        ).fetchone()[0]

        recent = con.execute(
            """
            SELECT * FROM history
            WHERE user_id = ?
            ORDER BY id DESC LIMIT 4
            """,
            (session["user_id"],)
        ).fetchall()

    return render_template(
        "dashboard.html",
        count=count,
        fav_count=fav_count,
        recent=recent
    )


# ---------------- FEATURE PAGES ----------------

@app.route("/translate")
def translate_page():
    return render_template("translate.html")


@app.route("/understand")
def understand_page():
    return render_template("understand.html")


@app.route("/reply")
def reply_page():
    return render_template("reply.html")


@app.route("/situations")
def situations_page():
    return render_template("situations.html")


@app.route("/learning")
def learning_page():
    return render_template("learning.html")


# ---------------- HISTORY PAGE ----------------

@app.route("/history")
@login_required
def history_page():
    with db() as con:
        rows = con.execute(
            """
            SELECT * FROM history
            WHERE user_id = ?
            ORDER BY id DESC LIMIT 100
            """,
            (session["user_id"],)
        ).fetchall()

    return render_template("history.html", rows=rows)


# ---------------- FAVORITES PAGE ----------------

@app.route("/favorites")
@login_required
def favorites_page():
    with db() as con:
        rows = con.execute(
            """
            SELECT * FROM favorites
            WHERE user_id = ?
            ORDER BY id DESC
            """,
            (session["user_id"],)
        ).fetchall()

    return render_template("favorites.html", rows=rows)




def ask_gemini(prompt):
    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        return None, (
            "GEMINI_API_KEY is missing. "
            "Please check your .env file."
        )

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=60000
            )
        )

        primary_model = os.getenv(
            "GEMINI_MODEL",
            "gemini-3.8-flash"
        )

        fallback_model = "gemini-3.5-flash-lite"

        models_to_try = [primary_model]

        if fallback_model != primary_model:
            models_to_try.append(fallback_model)

        last_error = None



        for model_name in models_to_try:

            for attempt in range(3):

                try:
                    print(
                        f"Gemini request: {model_name}, "
                        f"attempt {attempt + 1}/3"
                    )

                    response = client.models.generate_content(
                        model=model_name,
                        contents=prompt
                    )

                    if not response.text:
                        raise ValueError(
                            "Gemini returned an empty response."
                        )

                    return response.text.strip(), None

                except Exception as exc:

                    last_error = exc

                    error_code = getattr(exc, "code", None)
                    error_message = str(exc).lower()

                    retryable = (
                        error_code in (429, 500, 502, 503, 504)
                        or "503" in error_message
                        or "429" in error_message
                        or "unavailable" in error_message
                        or "resource exhausted" in error_message
                        or "internal server error" in error_message
                        or "deadline exceeded" in error_message
                    )

                    print(
                        f"Gemini error ({model_name}): {exc}"
                    )

                    if not retryable:
                        break

                    if attempt < 2:
                        wait_time = 2 ** (attempt + 1)

                        print(
                            f"Retrying in {wait_time} seconds..."
                        )

                        time.sleep(wait_time)

        print("All Gemini attempts failed:", last_error)

        return None, (
            "AI service is temporarily unavailable. "
            "Please try again in a few moments."
        )

    except Exception as exc:

        print("Gemini setup error:", exc)

        return None, (
            "Could not connect to the AI service. "
            "Please check your API configuration."
        )

# ---------------- LIVE CHAT TRANSLATION ----------------

def translate_chat_message(text, source_code, target_code):

    source_language = SUPPORTED_LANGUAGES.get(source_code)
    target_language = SUPPORTED_LANGUAGES.get(target_code)

    if not source_language or not target_language:
        return None, "Unsupported language."

    if source_code == target_code:
        return text, None

    prompt = f"""
You are KNN, a professional multilingual translator.

Translate the following chat message from
{source_language} to {target_language}.

Rules:
- Return only the translated message.
- Do not add explanations or headings.
- Preserve the original meaning and tone.
- Keep names and numbers accurate.
- Make the translation natural and conversational.

Message:
{text}
"""

    return ask_gemini(prompt)
# ---------------- BACKGROUND CHAT TRANSLATION ----------------

def translate_chat_message_background(
    message_id,
    conversation_id,
    text,
    source_code,
    target_code
):
    translated, err = translate_chat_message(
        text,
        source_code,
        target_code
    )

    status = "completed" if not err else "failed"

    with db() as con:
        con.execute("""
            UPDATE chat_messages
            SET translated_text = ?,
                translation_status = ?
            WHERE id = ?
        """, (
            translated,
            status,
            message_id
        ))
        con.commit()

        row = con.execute("""
            SELECT
                m.id,
                m.sender_id,
                u.name AS sender_name,
                m.original_text,
                m.source_language,
                m.translated_text,
                m.target_language,
                m.translation_status,
                m.created_at
            FROM chat_messages m
            JOIN users u ON u.id = m.sender_id
            WHERE m.id = ?
        """, (message_id,)).fetchone()

    if row:
        payload = dict(row)
        payload["conversation_id"] = conversation_id

        if err:
            payload["translation_error"] = err

        socketio.emit(
            "new_chat_message",
            payload,
            to=f"conversation_{conversation_id}"
        )

# ---------------- AI ASSISTANT API ----------------

@app.route("/api/assistant", methods=["POST"])
def assistant_api():
    data = request.get_json(silent=True) or {}

    feature = str(data.get("feature", "translate"))
    text = str(data.get("text", "")).strip()
    source = str(data.get("source", "Korean"))
    target = str(data.get("target", "English"))
    situation = str(data.get("situation", "Daily life"))

    if not text:
        return jsonify({
            "error": "Please enter some text first."
        }), 400

    if len(text) > 5000:
        return jsonify({
            "error": "Please keep input under 5,000 characters."
        }), 400

    if feature == "translate":
        prompt = f"""
You are KNN (Korean Native Navigator), a careful
Korean communication assistant.

Translate the user's text from {source} to {target}.
Situation: {situation}.

Return clear, useful output with these exact headings:
Translation:
Alternative:
Meaning and context:
Tone and formality:
Important vocabulary:

Keep the translation natural and do not invent details.

User text:
{text}
"""

    elif feature == "understand":
        prompt = f"""
You are KNN, an assistant for international
students in Korea.

Explain this Korean text for a learner.
Include English meaning, Bangla meaning, simple
explanation, context, tone/formality, and important
vocabulary.

Be accurate and concise.

Text:
{text}
"""

    elif feature == "reply":
        prompt = f"""
You are KNN, a Korean communication coach.

Situation: {situation}

Message received:
{text}

Suggest one natural and appropriate Korean reply.
Then provide its English meaning, Bangla meaning,
and a short explanation of politeness and tone.

Do not assume facts not supplied.
"""

    elif feature == "learning":
        prompt = f"""
You are KNN, a Korean language tutor for
international students.

Teach the topic:
{text}

Give 5 practical Korean expressions with Hangul,
pronunciation guide, English meaning, Bangla meaning,
and a short example situation.
"""

    else:
        return jsonify({
            "error": "Unknown feature."
        }), 400

    answer, error = ask_gemini(prompt)

    if error:
        return jsonify({"error": error}), 503

    if session.get("user_id"):
        with db() as con:
            con.execute(
                """
                INSERT INTO history
                (user_id, feature, source_text, result_text)
                VALUES (?, ?, ?, ?)
                """,
                (
                    session["user_id"],
                    feature,
                    text,
                    answer
                )
            )

    return jsonify({"result": answer})


# ---------------- SAVE FAVORITE ----------------

@app.route("/api/favorite", methods=["POST"])
@login_required
def favorite_api():
    data = request.get_json(silent=True) or {}

    source = str(data.get("source", "")).strip()
    result = str(data.get("result", "")).strip()

    if not source or not result:
        return jsonify({
            "error": "Nothing to save yet."
        }), 400

    with db() as con:
        con.execute(
            """
            INSERT INTO favorites (user_id, source_text, result_text)
            VALUES (?, ?, ?)
            """,
            (
                session["user_id"],
                source,
                result
            )
        )

    return jsonify({
        "message": "Saved to favorites."
    })



# ---------------- REMOVE FAVORITE ----------------

@app.route("/api/favorite/<int:favorite_id>", methods=["DELETE"])
@login_required
def remove_favorite_api(favorite_id):
    with db() as con:
        result = con.execute(
            """
            DELETE FROM favorites
            WHERE id = ? AND user_id = ?
            """,
            (favorite_id, session["user_id"])
        )

        if result.rowcount == 0:
            return jsonify({
                "error": "Favorite not found."
            }), 404

    return jsonify({
        "message": "Favorite removed successfully."
    })


# ---------------- CHAT & SOCKET ROUTES ----------------

@app.route("/chat")
@login_required
def chat_page():
    uid = session["user_id"]
    with db() as con:

        current_user = con.execute("SELECT name, email FROM users WHERE id=?", (uid,)).fetchone()

        if current_user and current_user["name"] and current_user["name"].strip():
            current_user_name = current_user["name"]
        elif current_user and current_user["email"]:
            current_user_name = current_user["email"].split('@')[0]
        else:
            current_user_name = "User"

        chats = con.execute("""SELECT c.id AS conversation_id,
            CASE WHEN c.user1_id=? THEN u2.id ELSE u1.id END AS other_user_id,
            CASE WHEN c.user1_id=? THEN u2.name ELSE u1.name END AS other_name,
            CASE WHEN c.user1_id=? THEN u2.profile_pic ELSE u1.profile_pic END AS other_pic,
            CASE WHEN c.user1_id=? THEN u2.email ELSE u1.email END AS other_email
            FROM conversations c JOIN users u1 ON u1.id=c.user1_id
            JOIN users u2 ON u2.id=c.user2_id
            WHERE c.user1_id=? OR c.user2_id=? ORDER BY c.id DESC""",
            (uid, uid, uid, uid, uid, uid)).fetchall()

    return render_template("chat.html", chats=chats, languages=SUPPORTED_LANGUAGES,
                           selected_language=current_user_language(uid),
                           current_user_id=uid,
                           current_user_name=current_user_name)



# =====================================
# START PRIVATE CHAT
# =====================================

@app.route("/api/chat/start", methods=["POST"])
@login_required
def start_chat():
    try:

        data = request.get_json(silent=True) or request.form or {}

        friend_email = str(
            data.get("friend_email") or data.get("email") or ""
        ).strip().lower()

        if not friend_email:
            return jsonify({
                "error": "Please provide a friend's email."
            }), 400

        current_uid = str(session.get("user_id"))

        with db() as con:
            curr_user = con.execute(
                "SELECT id, email FROM users WHERE id=? OR email=?",
                (current_uid, session.get("user_email"))
            ).fetchone()

            if not curr_user:
                return jsonify({
                    "error": "Current user not found."
                }), 404

            my_id = str(curr_user["id"])

            # Self Chat
            if (
                friend_email == "self"
                or friend_email == curr_user["email"].lower()
            ):
                friend_id = my_id

            else:
                friend = con.execute(
                    "SELECT id FROM users WHERE LOWER(email)=?",
                    (friend_email,)
                ).fetchone()

                if not friend:
                    return jsonify({
                        "error": "User not found."
                    }), 404

                friend_id = str(friend["id"])

            # Check existing conversation
            existing = con.execute("""
                SELECT id
                FROM conversations
                WHERE (user1_id = ? AND user2_id = ?)
                   OR (user1_id = ? AND user2_id = ?)
            """, (
                my_id,
                friend_id,
                friend_id,
                my_id
            )).fetchone()

            if existing:
                cid = existing["id"]

            else:
                cur = con.execute("""
                    INSERT INTO conversations (user1_id, user2_id)
                    VALUES (?, ?)
                """, (my_id, friend_id))

                con.commit()
                cid = cur.lastrowid

        return jsonify({
            "conversation_id": cid
        })

    except Exception as e:
        print("Start Chat Error:", str(e))
        return jsonify({
            "error": str(e)
        }), 500


# =====================================
# CHECK CONVERSATION ACCESS
# =====================================

def can_access_conversation(uid, cid):
    with db() as con:
        conv = con.execute("""
            SELECT id
            FROM conversations
            WHERE id=?
              AND (user1_id=? OR user2_id=?)
        """, (
            str(cid),
            str(uid),
            str(uid)
        )).fetchone()

        return conv is not None


# =====================================
# LOAD CHAT MESSAGES
# =====================================

@app.route("/api/chat/<int:cid>/messages")
@login_required
def chat_messages(cid):

    uid = session.get("user_id")

    if not can_access_conversation(uid, cid):
        return jsonify({
            "error": "Conversation not found."
        }), 404

    with db() as con:
        rows = con.execute("""
            SELECT
                m.id,
                m.sender_id,
                u.name AS sender_name,
                m.original_text,
                m.source_language,
                m.translated_text,
                m.target_language,
                m.translation_status,
                m.created_at
            FROM chat_messages m
            JOIN users u ON u.id = m.sender_id
            WHERE m.conversation_id=?
            ORDER BY m.id ASC
            LIMIT 300
        """, (cid,)).fetchall()

    return jsonify({
        "messages": [dict(r) for r in rows]
    })


# =====================================
# SOCKET.IO JOIN CHAT
# =====================================


@socketio.on("join_chat")
def socket_join_chat(data):

    data = data or {}
    uid = session.get("user_id")

    # Check login
    if not uid:
        emit("chat_error", {
            "error": "Please log in first."
        })
        return

    # Validate conversation ID
    try:
        cid = int(data.get("conversation_id", 0))
    except (TypeError, ValueError):
        emit("chat_error", {
            "error": "Invalid conversation."
        })
        return

    # Debug information
    print("\n===== FINAL CHAT DEBUG =====")
    print("Session UID:", repr(uid), type(uid))
    print("Conversation ID:", repr(cid), type(cid))

    with db() as con:
        conv = con.execute(
            """
            SELECT id, user1_id, user2_id
            FROM conversations
            WHERE id = ?
            """,
            (cid,)
        ).fetchone()

        print(
            "Database Conversation:",
            dict(conv) if conv else None
        )

    # Check conversation access
    access_result = can_access_conversation(uid, cid)
    print("Access Result:", access_result)
    print("============================\n")

    if not access_result:
        emit("chat_error", {
            "error": "You do not have access to this conversation."
        })
        return

    # Join conversation room
    join_room(f"conversation_{cid}")

    print(f"User {uid} joined conversation {cid}")

    emit("joined_chat", {
        "conversation_id": cid
    })


# =====================================
# SOCKET.IO SEND CHAT MESSAGE
# =====================================

@socketio.on("send_chat_message")
def socket_send_chat_message(data):

    uid = session.get("user_id")

    if not uid:
        emit("chat_error", {
            "error": "Please log in first."
        })
        return

    data = data or {}

    try:
        cid = int(data.get("conversation_id", 0))
    except (TypeError, ValueError):
        emit("chat_error", {
            "error": "Invalid conversation."
        })
        return

    text = str(data.get("text", "")).strip()

    source_code = str(
        data.get("source_language") or current_user_language(uid)
    )

    if not text:
        emit("chat_error", {
            "error": "Type a message first."
        })
        return

    if len(text) > 2000:
        emit("chat_error", {
            "error": "Messages must be 2,000 characters or fewer."
        })
        return

    if source_code not in SUPPORTED_LANGUAGES:
        emit("chat_error", {
            "error": "Choose Bangla, English, or Korean."
        })
        return

    if not can_access_conversation(uid, cid):
        emit("chat_error", {
            "error": "You do not have access to this conversation."
        })
        return

    with db() as con:
        conv = con.execute(
            "SELECT * FROM conversations WHERE id=?",
            (cid,)
        ).fetchone()

        if not conv:
            emit("chat_error", {
                "error": "Conversation not found."
            })
            return

        if str(conv["user1_id"]) == str(conv["user2_id"]):
           recipient_id = conv["user2_id"]

        elif str(conv["user1_id"]) == str(uid):
          recipient_id = conv["user2_id"]

        else:
          recipient_id = conv["user1_id"]

    target_code = current_user_language(recipient_id)

    # Save original message first
    with db() as con:
        cur = con.execute("""
            INSERT INTO chat_messages
            (
                conversation_id,
                sender_id,
                original_text,
                source_language,
                translated_text,
                target_language,
                translation_status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            cid,
            uid,
            text,
            source_code,
            None,
            target_code,
            "pending"
        ))

        con.commit()
        message_id = cur.lastrowid

        row = con.execute("""
            SELECT
                m.id,
                m.sender_id,
                u.name AS sender_name,
                m.original_text,
                m.source_language,
                m.translated_text,
                m.target_language,
                m.translation_status,
                m.created_at
            FROM chat_messages m
            JOIN users u ON u.id = m.sender_id
            WHERE m.id = ?
        """, (message_id,)).fetchone()

    if not row:
        emit("chat_error", {
            "error": "Failed to save message."
        })
        return

    payload = dict(row)
    payload["conversation_id"] = cid

    # Send original message immediately
    emit(
        "new_chat_message",
        payload,
        to=f"conversation_{cid}"
    )

    # Translate in background
    socketio.start_background_task(
        translate_chat_message_background,
        message_id,
        cid,
        text,
        source_code,
        target_code
    )

# =====================================
# LANGUAGE SETTINGS
# =====================================

@app.route("/language_settings", methods=["GET", "POST"])
def language_settings():

    if request.method == "POST":
        selected_lang = request.form.get("language")

        if selected_lang:
            session["user_language"] = selected_lang
            return redirect(url_for("chat_page"))

    return render_template(
        "language_settings.html",
        languages=SUPPORTED_LANGUAGES
    )


# =====================================
# RUN APPLICATION
# =====================================

import os

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))

    socketio.run(
        app,
        host='0.0.0.0',
        port=port,
        debug=True,
        allow_unsafe_werkzeug=True
    )
