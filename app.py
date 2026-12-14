from urllib.parse import unquote

from flask import Flask, abort, request
from extensions import db
import fcntl
import mimetypes
import os
import secrets

mimetypes.add_type('video/mp4', '.mp4')
mimetypes.add_type('video/mp4', '.m4v')
mimetypes.add_type('video/webm', '.webm')
mimetypes.add_type('video/quicktime', '.mov')
mimetypes.add_type('video/ogg', '.ogv')

# Initialize Flask app
app = Flask(__name__)


_WEAK_SECRET_KEYS = frozenset({
    'secret', 'changeme', 'change-me', 'password', 'password123',
    'dev', 'development', 'default', 'flask', 'choresrewards',
    'changemeplease', 'your-secret-key', 'secret-key', 'change_me',
})


def _env_secret_key():
    """Return CR_SECRET_KEY or SECRET_KEY when it is long enough to be a real key."""
    raw = os.environ.get('CR_SECRET_KEY') or os.environ.get('SECRET_KEY') or ''
    key = raw.strip()
    if not key:
        return None
    if key.lower() in _WEAK_SECRET_KEYS or len(key) < 16:
        print(
            '[auth] Ignoring CR_SECRET_KEY/SECRET_KEY because it is shorter than '
            '16 characters or a known placeholder. Using the key stored in the '
            'instance folder instead. Set CR_SECRET_KEY to a long random string.'
        )
        return None
    return key


def _load_secret_key(flask_app):
    """Return the Flask session signing key, without publishing it.

    The key used to be a literal in this file. Because it is committed here,
    every deployment of ChoresRewards shared the same one, and anyone could
    forge a signed session cookie for any instance. Now:

      1. CR_SECRET_KEY / SECRET_KEY from the environment, if set. This is what
         you want when running more than one process or container, since they
         all have to agree on the key.
      2. Otherwise a random key generated on first boot and persisted in the
         instance folder, next to the database. Existing installs keep working
         with no configuration, and sessions survive restarts.

    Generating without persisting would log everyone out on every restart.
    Gunicorn starts several workers at once. Each one used to write its own
    key and keep that copy, so a session signed by one worker was rejected by
    the next and login would not stick. They now take an exclusive lock on the
    key file: the first writer stores the key, and the others wait and read it.
    """
    env_key = _env_secret_key()
    if env_key:
        return env_key

    try:
        os.makedirs(flask_app.instance_path, exist_ok=True)
        key_path = os.path.join(flask_app.instance_path, 'secret_key')
        fd = os.open(key_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        # Read-only instance folder: still better than a published constant,
        # at the cost of sessions not surviving a restart.
        return secrets.token_hex(32)

    try:
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError:
            pass
        os.lseek(fd, 0, os.SEEK_SET)
        existing = os.read(fd, 4096).decode('utf-8', 'replace').strip()
        if existing:
            return existing
        generated = secrets.token_hex(32)
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, generated.encode('utf-8'))
        os.fsync(fd)
        return generated
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


app.secret_key = _load_secret_key(app)
# HttpOnly and SameSite=Lax always. Secure is decided per request so a LAN
# http:// address still accepts the cookie, and https:// (Caddy, Cloudflare)
# marks it Secure. Override with CR_COOKIE_SECURE=0 or 1.
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = False
# Configure SQLite database
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = 'static/uploads'  # Add this line
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB cap so oversized uploads get a clean error instead of a dropped connection

from flask import jsonify as _jsonify

@app.errorhandler(413)
def _handle_too_large(e):
    return _jsonify({'success': False, 'error': 'Upload too large. Please upload fewer/smaller files at once.'}), 413

db.init_app(app)  # Initialize db with the app

# Import routes after app is created (to avoid circular imports)

# Import quiz questions
import sys
import os
quiz_path = os.path.join(os.path.dirname(__file__), 'quiz_questions.py')
if quiz_path not in sys.path:
    sys.path.append(os.path.dirname(__file__))
from quiz_questions import quiz_questions

from routes import (
    ensure_quiz_correct_minutes,
    filename_has_executable_extension,
    raise_extra_chore_screen_time,
    routes_bp,
)
from models import format_tech_minutes, minutes_from_points, tech_minutes_for_chore

app.jinja_env.filters['tech_time'] = format_tech_minutes
app.jinja_env.filters['as_minutes'] = minutes_from_points
app.jinja_env.filters['chore_minutes'] = tech_minutes_for_chore


# Register the Blueprint

# Main route: pass quiz_questions to template

app.register_blueprint(routes_bp)


@app.before_request
def _block_script_files_under_uploads():
    """Refuse to serve a script that landed in the public uploads folder.

    Profile photos, reward images, and sounds are static files. Saving one
    with a PHP, HTML, or server-config name must not make it fetchable.
    """
    path = unquote(request.path or '').replace('\\', '/')
    if not path.lower().startswith('/static/uploads/'):
        return None
    name = path.rsplit('/', 1)[-1]
    if filename_has_executable_extension(name):
        abort(404)

from usage_page import usage_bp
app.register_blueprint(usage_bp)

from auth_guard import ProxyAwareSessionInterface, install_auth
app.session_interface = ProxyAwareSessionInterface()
install_auth(app)

# Create database tables
with app.app_context():
    db.create_all()
    # Safe migration: add age column to person table if it doesn't exist
    from sqlalchemy import inspect, text
    inspector = inspect(db.engine)
    existing_columns = [col['name'] for col in inspector.get_columns('person')]
    if 'age' not in existing_columns:
        db.session.execute(text('ALTER TABLE person ADD COLUMN age INTEGER'))
        db.session.commit()
        # One-time data migration from person_ages.json
        import json as _json, os as _os
        age_file = _os.path.join(_os.path.dirname(__file__), 'person_ages.json')
        if _os.path.exists(age_file):
            from models import Person
            with open(age_file) as f:
                ages = _json.load(f)
            for person in Person.query.all():
                age_val = ages.get(str(person.id))
                if age_val is not None:
                    person.age = int(age_val)
            db.session.commit()

    # Safe migration: add vehicle and photo columns to organise_item
    if 'organise_item' in inspector.get_table_names():
        org_cols = [col['name'] for col in inspector.get_columns('organise_item')]
        _org_new = [
            ('photo_filename', 'VARCHAR(255)'),
            ('vehicle_make', 'VARCHAR(100)'),
            ('vehicle_model', 'VARCHAR(100)'),
            ('vehicle_year', 'INTEGER'),
            ('vehicle_rego', 'VARCHAR(20)'),
            ('current_odometer', 'INTEGER'),
            ('next_service_date', 'DATE'),
            ('next_service_mileage', 'INTEGER'),
            ('next_service_explicit', 'BOOLEAN DEFAULT 0'),
            ('parent_id', 'INTEGER'),
            ('archived', 'BOOLEAN DEFAULT 0'),
        ]
        _org_changed = False
        for _cn, _ct in _org_new:
            if _cn not in org_cols:
                db.session.execute(text(f'ALTER TABLE organise_item ADD COLUMN {_cn} {_ct}'))
                _org_changed = True
        if _org_changed:
            db.session.commit()

    # Safe migration: add next_service_date and next_service_mileage to vehicle_service
    if 'vehicle_service' in inspector.get_table_names():
        svc_cols = [col['name'] for col in inspector.get_columns('vehicle_service')]
        _svc_new = [
            ('next_service_date', 'DATE'),
            ('next_service_mileage', 'INTEGER'),
        ]
        _svc_changed = False
        for _cn, _ct in _svc_new:
            if _cn not in svc_cols:
                db.session.execute(text(f'ALTER TABLE vehicle_service ADD COLUMN {_cn} {_ct}'))
                _svc_changed = True
        if _svc_changed:
            db.session.commit()

    # Safe migration: add icon column to chore table
    if 'chore' in inspector.get_table_names():
        chore_cols = [col['name'] for col in inspector.get_columns('chore')]
        if 'icon' not in chore_cols:
            db.session.execute(text('ALTER TABLE chore ADD COLUMN icon VARCHAR(20)'))
            db.session.commit()
        if 'is_extra' not in chore_cols:
            db.session.execute(text('ALTER TABLE chore ADD COLUMN is_extra BOOLEAN DEFAULT 0'))
            db.session.commit()
        if 'extra_id' not in chore_cols:
            db.session.execute(text('ALTER TABLE chore ADD COLUMN extra_id VARCHAR(32)'))
            db.session.commit()

    # Extra chores used to store a 1–5 effort score in the points column.
    # Tech Time treated that as minutes. Raise those rows to 10–20 minutes.
    # Points, cash, and regular chores are not rewritten.
    raise_extra_chore_screen_time()
    # A correct quiz used to pay the ordinary all-chores bonus (10 minutes
    # in Tech Time). Store 20 minutes without rewriting other bonus settings
    # or minutes that were already awarded.
    ensure_quiz_correct_minutes()

    # Tech time keeps a ledger table (tech_time_entry). create_all() above
    # creates it on an existing database and does not rewrite person.points
    # or chore rows. Weeks expire by summing the current Monday only.

    # Clear stale upload references: null any avatar/image_url that points to a
    # file that no longer exists on disk (happens after container rebuilds when
    # the uploads volume is not yet mapped).
    import os as _os
    from models import Person, Reward
    upload_folder = _os.path.join(app.root_path, 'static', 'uploads')
    changed = 0
    for person in Person.query.all():
        if person.avatar and person.avatar != 'default_avatar.png':
            path = _os.path.join(upload_folder, person.avatar)
            if not _os.path.exists(path):
                person.avatar = None
                changed += 1
    for reward in Reward.query.all():
        if reward.image_url and reward.image_url.startswith('/static/uploads/'):
            filename = reward.image_url.split('/static/uploads/')[-1]
            path = _os.path.join(upload_folder, filename)
            if not _os.path.exists(path):
                reward.image_url = None
                changed += 1
    if changed:
        db.session.commit()
        print(f"[startup] Cleared {changed} stale upload reference(s) from DB.")

import telemetry
telemetry.start(app)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=3000)
