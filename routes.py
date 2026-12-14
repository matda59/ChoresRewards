def load_person_ages():
    return {str(p.id): p.age for p in Person.query.all() if p.age is not None}

def save_person_ages(ages):
    for person in Person.query.all():
        age_val = ages.get(str(person.id))
        person.age = int(age_val) if age_val is not None else None
    db.session.commit()

# dont add code above this
from flask import Blueprint, current_app, g, jsonify, redirect, render_template, request, url_for
import requests
from zoneinfo import ZoneInfo
from extensions import db
from models import (
    Person, Chore, Reward, ActivityLog, log_activity, AppSetting,
    PersonStreak, PersonBadge, BADGE_DEFINITIONS, TechTimeEntry,
    current_tech_week_start, extra_chore_screen_minutes, format_tech_minutes,
    minutes_from_points, tech_minutes_for_chore, tech_time_balance,
    tech_time_balances, week_start_for_instant,
)
from flask import session, redirect, url_for
from flask import session
from collections import defaultdict
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta, timezone, date
import os
import uuid
import random
import time as _time
from urllib.parse import quote, unquote
from contextlib import contextmanager
import re
import json as _json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import fcntl
from auth_guard import acceptable_secret, pin_matches, sees_adult_alerts, start_family_session

try:
    from google.oauth2 import service_account as _gsa
    from google.auth.transport.requests import Request as _GoogleRequest
    _GOOGLE_AUTH_AVAILABLE = True
except ImportError:
    _gsa = None
    _GoogleRequest = None
    _GOOGLE_AUTH_AVAILABLE = False

routes_bp = Blueprint('routes', __name__)

# Script and server-config suffixes. A file with one of these anywhere in its
# name must not be stored under static/uploads or sent back to the browser.
# Gunicorn does not execute PHP, but the upload folder is public, and a
# front-end web server that maps these extensions would run them.
EXECUTABLE_UPLOAD_EXTENSIONS = frozenset({
    'php', 'php3', 'php4', 'php5', 'php7', 'php8', 'phtml', 'phar', 'phps',
    'pht', 'phpt', 'pgif', 'inc', 'asp', 'aspx', 'asa', 'cer', 'jsp', 'jspx',
    'cgi', 'pl', 'py', 'pyc', 'sh', 'exe', 'dll', 'so', 'html', 'htm',
    'xhtml', 'shtml', 'svg', 'js', 'mjs', 'htaccess',
})
_BLOCKED_UPLOAD_BASENAMES = frozenset({
    '.htaccess', '.htpasswd', '.user.ini', 'user.ini', '.php.ini', 'php.ini',
    'web.config', 'htaccess', 'htpasswd',
})
REWARD_IMAGE_EXTENSIONS = frozenset({'png', 'jpg', 'jpeg', 'gif', 'webp'})


def filename_has_executable_extension(filename):
    """True when a name could be executed or interpreted if it were fetched."""
    if not isinstance(filename, str) or not filename:
        return False
    raw_base = filename.replace('\\', '/').rsplit('/', 1)[-1]
    candidates = [raw_base]
    cleaned = secure_filename(filename)
    if cleaned and cleaned not in candidates:
        candidates.append(cleaned)
    for name in candidates:
        if name.lower() in _BLOCKED_UPLOAD_BASENAMES:
            return True
        parts = [part for part in name.lower().split('.')[1:] if part]
        if any(part in EXECUTABLE_UPLOAD_EXTENSIONS for part in parts):
            return True
    return False


def safe_stored_extension(filename, allowed):
    """Return a single allowlisted extension such as '.jpg', or None.

    Rejects null bytes and names that hide a script suffix, including
    double extensions like shell.php.jpg. The caller stores the file under
    a generated name plus this extension, never the original filename.
    """
    if not isinstance(filename, str) or not filename or '\x00' in filename:
        return None
    if filename_has_executable_extension(filename):
        return None
    cleaned = secure_filename(filename)
    if not cleaned:
        return None
    ext = os.path.splitext(cleaned)[1].lower()
    allowed_norm = set()
    for item in allowed:
        item = str(item).lower()
        if not item.startswith('.'):
            item = '.' + item
        allowed_norm.add(item)
    if ext not in allowed_norm:
        return None
    return ext


# ── Quiz Questions storage ─────────────────────────────────────────────────────
# Questions are stored in a writable JSON file in the instance folder so they can
# be edited from the Settings UI. On first run the file is seeded from the bundled
# quiz_questions.py defaults.
QUIZ_QUESTIONS_FILENAME = 'quiz_questions.json'
QUIZ_QUESTION_TYPES = ('animal_image', 'animal_sound', 'landmark', 'fact')
QUIZ_DIFFICULTIES = ('easy', 'complex', 'challenge')
# Screen minutes for a correct daily quiz in Tech Time.
# The previous award was the ordinary all-chores bonus, whose default is 10.
QUIZ_CORRECT_SCREEN_MINUTES = 20


def _quiz_questions_path():
    return os.path.join(current_app.instance_path, QUIZ_QUESTIONS_FILENAME)


def ensure_quiz_correct_minutes():
    """Make a correct quiz worth 20 screen minutes.

    Older installs had no separate quiz amount, so a right answer paid the
    all-chores bonus (10 minutes when Tech Time uses the default). If that
    old amount, or nothing, is stored, replace it with 20. Other bonus
    settings and minutes already on the ledger are left as they are.
    """
    raw = AppSetting.get('quiz_correct_minutes')
    if str(raw).strip() == str(QUIZ_CORRECT_SCREEN_MINUTES):
        return QUIZ_CORRECT_SCREEN_MINUTES
    AppSetting.set('quiz_correct_minutes', str(QUIZ_CORRECT_SCREEN_MINUTES))
    return QUIZ_CORRECT_SCREEN_MINUTES


def _with_challenge_questions(questions):
    """Add the age 10–11 bank once. Later edits in Settings are kept."""
    from quiz_challenge import challenge_questions
    if any(isinstance(item, dict) and item.get('difficulty') == 'challenge' for item in questions):
        return list(questions), False
    return list(questions) + list(challenge_questions), True


def load_quiz_questions():
    """Load quiz questions from the writable JSON file, seeding from the bundled
    quiz_questions.py defaults on first run."""
    path = _quiz_questions_path()
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = _json.load(f)
            if isinstance(data, list):
                merged, changed = _with_challenge_questions(data)
                if changed:
                    save_quiz_questions(merged)
                return merged
        except Exception:
            pass
    # Seed from bundled defaults plus the older-child challenge bank.
    try:
        from quiz_questions import quiz_questions as _default_questions
        seeded, _changed = _with_challenge_questions(list(_default_questions))
        save_quiz_questions(seeded)
        return seeded
    except Exception:
        return []


EXTRA_CHORES_DEFAULTS = [
    {'title': 'Put toys in the toy box', 'points': 1, 'min_age': 3, 'icon': '🧸'},
    {'title': 'Make your bed extra neat', 'points': 1, 'min_age': 4, 'icon': '🛏️'},
    {'title': 'Wipe the kitchen table', 'points': 1, 'min_age': 4, 'icon': '🧽'},
    {'title': 'Water the plants', 'points': 1, 'min_age': 4, 'icon': '🌱'},
    {'title': 'Clean the toy room', 'points': 2, 'min_age': 5, 'icon': '🎮'},
    {'title': 'Help fold laundry', 'points': 2, 'min_age': 5, 'icon': '👕'},
    {'title': 'Vacuum a room', 'points': 2, 'min_age': 6, 'icon': '🧹'},
    {'title': 'Empty the dishwasher', 'points': 2, 'min_age': 6, 'icon': '🍽️'},
    {'title': 'Clean up dog poo outside', 'points': 2, 'min_age': 6, 'icon': '🐶'},
    {'title': 'Take out the rubbish', 'points': 2, 'min_age': 7, 'icon': '🗑️'},
    {'title': 'Clean the bathroom', 'points': 3, 'min_age': 8, 'icon': '🚿'},
    {'title': 'Cook dinner for the family', 'points': 5, 'min_age': 10, 'icon': '🍳'},
]


def _normalise_extra_chore(raw, sort_order=0):
    if not isinstance(raw, dict):
        return None
    title = str(raw.get('title', '')).strip()[:100]
    if not title:
        return None
    extra_id = re.sub(r'[^a-z0-9]', '', str(raw.get('id', '')).strip().lower())[:32]
    if not extra_id:
        extra_id = uuid.uuid4().hex[:16]
    try:
        points = float(raw.get('points', 1) or 1)
    except (TypeError, ValueError):
        points = 1.0
    if points < 0:
        points = 0.0
    try:
        min_age = int(raw.get('min_age', 0) or 0)
    except (TypeError, ValueError):
        min_age = 0
    min_age = max(0, min(min_age, 18))
    max_age = raw.get('max_age', None)
    try:
        max_age = int(max_age) if max_age not in (None, '', False) else None
    except (TypeError, ValueError):
        max_age = None
    if max_age is not None:
        max_age = max(min_age, min(max_age, 18))
    icon = str(raw.get('icon', '') or '').strip()[:20]
    enabled = raw.get('enabled', True)
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() not in ('0', 'false', 'off', 'no')
    else:
        enabled = bool(enabled)
    return {
        'id': extra_id,
        'title': title,
        'points': points,
        'min_age': min_age,
        'max_age': max_age,
        'icon': icon,
        'enabled': enabled,
        'sort_order': int(raw.get('sort_order', sort_order) or sort_order),
    }


def _seed_extra_chores():
    seeded = []
    for index, item in enumerate(EXTRA_CHORES_DEFAULTS):
        extra = _normalise_extra_chore(item, sort_order=index)
        if extra:
            seeded.append(extra)
    return seeded


def _save_extra_chores(extras):
    stored = []
    for extra in extras if isinstance(extras, list) else []:
        if not isinstance(extra, dict):
            continue
        stored.append({key: extra[key] for key in (
            'id', 'title', 'points', 'min_age', 'max_age', 'icon', 'enabled', 'sort_order',
        ) if key in extra})
    AppSetting.set('extra_chores_json', _json.dumps(stored))


def _screen_minutes_replacement(points):
    """New stored minutes when this extra still pays under 10, else None."""
    if minutes_from_points(points) >= 10:
        return None
    updated = extra_chore_screen_minutes(points)
    try:
        if Decimal(str(0 if points is None else points)) == Decimal(updated):
            return None
    except (InvalidOperation, ValueError, TypeError):
        pass
    return updated


def _raise_catalog_screen_time(extras):
    """In Tech Time, store 10–20 minutes on catalog extras still under 10.

    Points and cash keep the effort score. Returns True when a row changed.
    """
    if AppSetting.get_reward_system() != 'tech_time':
        return False
    changed = False
    for extra in extras:
        updated = _screen_minutes_replacement(extra.get('points'))
        if updated is None:
            continue
        extra['points'] = updated
        changed = True
    return changed


def _publish_extra_chores(extras, save=False):
    if _raise_catalog_screen_time(extras):
        save = True
    if save:
        _save_extra_chores(extras)
    published = []
    for extra in extras:
        item = dict(extra)
        item['screen_minutes'] = extra_chore_screen_minutes(item.get('points'))
        published.append(item)
    return published


def raise_extra_chore_screen_time():
    """Raise stored screen time on extra chores that still pay under 10 minutes.

    Idempotent. Runs only while the household uses Tech Time, so points, cash,
    and regular chores stay as they are. Already-awarded ledger rows are left
    alone. Safe to call on every startup and again after switching to Tech Time.
    """
    if AppSetting.get_reward_system() != 'tech_time':
        return 0
    changed = 0
    for chore in Chore.query.filter(Chore.is_extra.is_(True)).all():
        updated = _screen_minutes_replacement(chore.points)
        if updated is None:
            continue
        chore.points = updated
        changed += 1
    raw = AppSetting.get('extra_chores_json', '')
    if raw:
        try:
            data = _json.loads(raw)
        except Exception:
            data = None
        if isinstance(data, list) and data:
            extras = []
            seen = set()
            for index, item in enumerate(data):
                extra = _normalise_extra_chore(item, sort_order=index)
                if not extra or extra['id'] in seen:
                    continue
                seen.add(extra['id'])
                extras.append(extra)
            if _raise_catalog_screen_time(extras):
                _save_extra_chores(extras)
                changed += 1
    if changed:
        db.session.commit()
    return changed


def _get_extra_chores():
    raw = AppSetting.get('extra_chores_json', '')
    if not raw:
        return _publish_extra_chores(_seed_extra_chores(), save=True)
    try:
        data = _json.loads(raw)
    except Exception:
        data = []
    if not isinstance(data, list) or not data:
        return _publish_extra_chores(_seed_extra_chores(), save=True)
    cleaned = []
    seen = set()
    for index, item in enumerate(data):
        extra = _normalise_extra_chore(item, sort_order=index)
        if not extra or extra['id'] in seen:
            continue
        seen.add(extra['id'])
        cleaned.append(extra)
    cleaned.sort(key=lambda e: (e.get('sort_order', 0), e['title'].lower()))
    return _publish_extra_chores(cleaned)


def _person_age_value(person):
    try:
        age = int(person.age) if person and person.age is not None else None
    except (TypeError, ValueError):
        age = None
    return age if age is not None else 4


def _extra_matches_age(extra, age):
    min_age = int(extra.get('min_age') or 0)
    max_age = extra.get('max_age')
    if age < min_age:
        return False
    if max_age not in (None, '') and age > int(max_age):
        return False
    return True


def _extras_for_person(person):
    age = _person_age_value(person)
    return [e for e in _get_extra_chores() if e.get('enabled', True) and _extra_matches_age(e, age)]


def save_quiz_questions(questions):
    """Persist the list of quiz questions to the instance JSON file."""
    path = _quiz_questions_path()
    os.makedirs(current_app.instance_path, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        _json.dump(questions, f, indent=2, ensure_ascii=False)


def _normalise_quiz_question(raw):
    """Validate and normalise a single question dict coming from the editor.
    Returns a cleaned dict or raises ValueError."""
    if not isinstance(raw, dict):
        raise ValueError('Each question must be an object')
    qtype = str(raw.get('type', '')).strip()
    if qtype not in QUIZ_QUESTION_TYPES:
        raise ValueError(f'Invalid question type: {qtype!r}')
    question_text = str(raw.get('question', '')).strip()
    if not question_text:
        raise ValueError('Question text is required')
    choices = raw.get('choices', [])
    if not isinstance(choices, list):
        raise ValueError('Choices must be a list')
    choices = [str(c).strip() for c in choices if str(c).strip()]
    if len(choices) < 2:
        raise ValueError('Each question needs at least two answer choices')
    answer = str(raw.get('answer', '')).strip()
    if answer not in choices:
        raise ValueError('The correct answer must match one of the choices')
    difficulty = str(raw.get('difficulty', 'complex')).strip()
    if difficulty not in QUIZ_DIFFICULTIES:
        difficulty = 'complex'
    cleaned = {
        'type': qtype,
        'question': question_text,
        'choices': choices,
        'answer': answer,
        'difficulty': difficulty,
    }
    if qtype in ('animal_image', 'landmark'):
        image = str(raw.get('image', '')).strip()
        if not image:
            raise ValueError('Image questions require an image path')
        cleaned['image'] = image
    elif qtype == 'animal_sound':
        sound = str(raw.get('sound', '')).strip()
        if not sound:
            raise ValueError('Sound questions require a sound path')
        cleaned['sound'] = sound
    return cleaned


def _write_key_request():
    """True when this request was authorised by the write API key.

    The session gate only sets the flag for an allowlisted request, and it
    does not save a session cookie for that request.
    """
    return bool(getattr(g, 'cr_write_api', False))


def _api_actor_name():
    if _write_key_request():
        return 'Assistant'
    return session.get('person_name') or session.get('adult_name') or None


def _adult_required():
    """Return a 403 JSON response if the session is not in adult mode, else None."""
    if _write_key_request():
        return None
    if not session.get('adult_mode', False):
        return jsonify({'success': False, 'error': 'Adult authorisation required'}), 403
    return None


def _adult_page_required():
    """Redirect when a locked or child session opens an adult page."""
    if not session.get('adult_mode', False):
        return redirect(url_for('routes.index'))
    return None

GOOGLE_CALENDAR_CACHE = {
    'cache_key': None,
    'expires_at': None,
    'events': [],
    'error': None,
}

# ── PIN Brute-Force Protection ─────────────────────────────────────────────────
# Shared across Gunicorn workers via the instance folder. time.time() is used
# because each process has its own monotonic clock.
_PIN_ATTEMPTS = {}        # in-memory fallback when the instance folder is not writable
_MAX_PIN_ATTEMPTS = 3     # failures before lockout
_PIN_LOCKOUT_SECONDS = 120 # lockout duration

def _rl_key():
    """Rate-limit key: the client IP, preferring the proxy headers Caddy and Cloudflare set."""
    for header in ('CF-Connecting-IP', 'X-Real-IP', 'X-Forwarded-For'):
        value = (request.headers.get(header) or '').split(',')[0].strip()
        if value:
            return f'pin:{value}'
    return f'pin:{request.remote_addr or "0.0.0.0"}'

def _rl_store_path():
    try:
        folder = current_app.instance_path
        os.makedirs(folder, exist_ok=True)
        return os.path.join(folder, 'pin_attempts.json')
    except Exception:
        return None

def _rl_prune(data, now):
    if len(data) <= 1000:
        return
    cutoff = now - _PIN_LOCKOUT_SECONDS * 2
    stale = [
        key for key, entry in list(data.items())
        if not isinstance(entry, dict) or not entry.get('locked_until') or entry['locked_until'] < cutoff
    ]
    for key in stale:
        data.pop(key, None)

def _rl_update(mutator):
    """Run mutator(store) under an exclusive lock so every worker shares one counter."""
    path = _rl_store_path()
    if not path:
        return mutator(_PIN_ATTEMPTS)
    lock_path = path + '.lock'
    with open(lock_path, 'a+', encoding='utf-8') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            data = {}
            if os.path.exists(path):
                try:
                    with open(path, 'r', encoding='utf-8') as handle:
                        loaded = _json.load(handle)
                    if isinstance(loaded, dict):
                        data = loaded
                except Exception:
                    data = {}
            result = mutator(data)
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as handle:
                _json.dump(data, handle)
            os.replace(tmp, path)
            return result
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

def _rl_check(key):
    """Return (allowed, retry_after_seconds). allowed=False when IP is locked out."""
    now = _time.time()

    def mutate(data):
        entry = data.get(key) if isinstance(data.get(key), dict) else {}
        locked = entry.get('locked_until') or 0
        if locked and now < locked:
            return False, max(1, int(locked - now) + 1)
        return True, 0

    return _rl_update(mutate)

def _rl_fail(key):
    """Record a failed attempt. Returns remaining attempts (0 = just locked out)."""
    now = _time.time()

    def mutate(data):
        entry = data.get(key) if isinstance(data.get(key), dict) else {'count': 0, 'locked_until': 0}
        locked = entry.get('locked_until') or 0
        if locked and now >= locked:
            entry = {'count': 0, 'locked_until': 0}
        entry['count'] = int(entry.get('count') or 0) + 1
        if entry['count'] >= _MAX_PIN_ATTEMPTS:
            entry['locked_until'] = now + _PIN_LOCKOUT_SECONDS
            entry['count'] = 0
            data[key] = entry
            _rl_prune(data, now)
            return 0
        data[key] = entry
        return _MAX_PIN_ATTEMPTS - entry['count']

    return _rl_update(mutate)

def _rl_success(key):
    """Clear attempt record after a successful login."""
    def mutate(data):
        data.pop(key, None)
        return None

    _rl_update(mutate)


def is_google_calendar_feature_enabled():
    raw_value = os.getenv('ENABLE_GOOGLE_CALENDAR')
    if raw_value is None:
        return True
    return raw_value.strip().lower() in ('1', 'true', 'yes', 'on')


def _safe_int(value, default, minimum, maximum):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(maximum, parsed))


def _format_event_datetime(dt_obj):
    return dt_obj.strftime('%a %d %b, %I:%M %p').lstrip('0').replace(' 0', ' ')


def _google_event_color_hex(color_id):
    google_palette = {
        '1': '#7986cb',
        '2': '#33b679',
        '3': '#8e24aa',
        '4': '#e67c73',
        '5': '#f6bf26',
        '6': '#f4511e',
        '7': '#039be5',
        '8': '#616161',
        '9': '#3f51b5',
        '10': '#0b8043',
        '11': '#d50000',
    }
    return google_palette.get(str(color_id), '#4285f4')


def _hex_to_rgba(hex_color, alpha):
    color = (hex_color or '').lstrip('#')
    if len(color) != 6:
        return f'rgba(66,133,244,{alpha})'
    try:
        red = int(color[0:2], 16)
        green = int(color[2:4], 16)
        blue = int(color[4:6], 16)
        return f'rgba({red},{green},{blue},{alpha})'
    except ValueError:
        return f'rgba(66,133,244,{alpha})'


def _format_duration_minutes(total_minutes):
    if total_minutes is None or total_minutes < 0:
        return ''
    hours, minutes = divmod(total_minutes, 60)
    if hours and minutes:
        return f'{hours}h {minutes}m'
    if hours:
        return f'{hours}h'
    return f'{minutes}m'


def _layout_day_events(events):
    """Assign col_index/col_count to overlapping timed events so they can be
    rendered side-by-side on a time-axis grid, like Google Calendar's day view."""
    if not events:
        return events
    sorted_events = sorted(events, key=lambda e: (e['start_minutes'], e['duration_minutes']))
    clusters = []
    current_cluster = []
    current_end = None
    for ev in sorted_events:
        start = ev['start_minutes']
        end = start + ev['duration_minutes']
        if current_cluster and start < current_end:
            current_cluster.append(ev)
            current_end = max(current_end, end)
        else:
            if current_cluster:
                clusters.append(current_cluster)
            current_cluster = [ev]
            current_end = end
    if current_cluster:
        clusters.append(current_cluster)

    for cluster in clusters:
        columns_end = []
        for ev in cluster:
            placed = False
            for idx, col_end in enumerate(columns_end):
                if ev['start_minutes'] >= col_end:
                    columns_end[idx] = ev['start_minutes'] + ev['duration_minutes']
                    ev['col_index'] = idx
                    placed = True
                    break
            if not placed:
                columns_end.append(ev['start_minutes'] + ev['duration_minutes'])
                ev['col_index'] = len(columns_end) - 1
        col_count = len(columns_end)
        for ev in cluster:
            ev['col_count'] = col_count
    return sorted_events


def _form_flag_is_true(value):
    """Interpret a JSON or form boolean. Missing values are not true."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ('on', 'true', '1', 'yes')
    return False


def _round_points(value):
    try:
        return float(Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError):
        return 0.0


MEAL_TYPES = ('breakfast', 'lunch', 'dinner')
MEAL_WEEKDAY_KEYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


def _get_week_start(target_date=None):
    target = target_date or _family_today()
    return target - timedelta(days=target.weekday())


def _build_default_meal_plan(week_start):
    default_plan = {}
    for offset in range(7):
        day_key = (week_start + timedelta(days=offset)).isoformat()
        default_plan[day_key] = {meal_type: '' for meal_type in MEAL_TYPES}
    return default_plan


def _build_default_meal_recurring():
    return {
        weekday: {
            meal_type: {'enabled': False, 'value': ''}
            for meal_type in MEAL_TYPES
        }
        for weekday in MEAL_WEEKDAY_KEYS
    }


def _normalize_meal_plan(raw_plan, week_start):
    normalized = _build_default_meal_plan(week_start)
    if not isinstance(raw_plan, dict):
        return normalized

    for day_key, meals in normalized.items():
        source_day = raw_plan.get(day_key, {})
        if not isinstance(source_day, dict):
            continue
        for meal_type in MEAL_TYPES:
            value = source_day.get(meal_type, '')
            normalized[day_key][meal_type] = str(value).strip()[:120] if value is not None else ''
    return normalized


def _extract_meal_plan_overrides(raw_plan, week_start):
    overrides = {}
    if not isinstance(raw_plan, dict):
        return overrides

    for offset in range(7):
        day_key = (week_start + timedelta(days=offset)).isoformat()
        source_day = raw_plan.get(day_key)
        if not isinstance(source_day, dict):
            continue

        overrides[day_key] = {}
        for meal_type in MEAL_TYPES:
            if meal_type not in source_day:
                continue

            value = source_day.get(meal_type, '')
            overrides[day_key][meal_type] = str(value).strip()[:120] if value is not None else ''

    return overrides


def _normalize_meal_recurring(raw_recurring):
    normalized = _build_default_meal_recurring()
    if not isinstance(raw_recurring, dict):
        return normalized

    for weekday in MEAL_WEEKDAY_KEYS:
        source_day = raw_recurring.get(weekday, {})
        if not isinstance(source_day, dict):
            continue

        for meal_type in MEAL_TYPES:
            source_entry = source_day.get(meal_type, {})
            if isinstance(source_entry, dict):
                raw_value = source_entry.get('value', '')
                is_enabled = bool(source_entry.get('enabled'))
            else:
                raw_value = source_entry
                is_enabled = bool(source_entry)

            value = str(raw_value).strip()[:120] if raw_value is not None else ''
            normalized[weekday][meal_type] = {
                'enabled': bool(is_enabled and value),
                'value': value,
            }

    return normalized


def _merge_meal_plan_with_recurring(raw_plan, recurring_plan, week_start):
    merged = _build_default_meal_plan(week_start)
    overrides = _extract_meal_plan_overrides(raw_plan, week_start)

    for offset in range(7):
        current_day = week_start + timedelta(days=offset)
        day_key = current_day.isoformat()
        weekday_key = MEAL_WEEKDAY_KEYS[current_day.weekday()]
        recurring_day = recurring_plan.get(weekday_key, {})

        for meal_type in MEAL_TYPES:
            recurring_entry = recurring_day.get(meal_type, {})
            recurring_value = str(recurring_entry.get('value', '')).strip()
            if recurring_entry.get('enabled') and recurring_value:
                merged[day_key][meal_type] = recurring_value[:120]

        for meal_type, value in overrides.get(day_key, {}).items():
            # A saved blank is not a plan. The planner used to store one for
            # every untouched slot, and that blank then hid the weekly meal.
            if str(value or '').strip():
                merged[day_key][meal_type] = value

    return merged


def _meal_overrides_to_store(plan_for_week, recurring_plan, week_start):
    """Persist only this week's one-off meals.

    Blank slots and slots that match the weekly repeat are left out, so the
    repeat keeps showing and can still be renamed later.
    """
    stored = {}
    for offset in range(7):
        current_day = week_start + timedelta(days=offset)
        day_key = current_day.isoformat()
        weekday_key = MEAL_WEEKDAY_KEYS[current_day.weekday()]
        source = plan_for_week.get(day_key, {})
        if not isinstance(source, dict):
            continue
        day_out = {}
        recurring_day = recurring_plan.get(weekday_key, {}) if isinstance(recurring_plan, dict) else {}
        for meal_type in MEAL_TYPES:
            value = str(source.get(meal_type, '') or '').strip()[:120]
            recurring_entry = recurring_day.get(meal_type, {}) if isinstance(recurring_day, dict) else {}
            recurring_value = ''
            if isinstance(recurring_entry, dict) and recurring_entry.get('enabled'):
                recurring_value = str(recurring_entry.get('value', '') or '').strip()
            if value and value != recurring_value:
                day_out[meal_type] = value
        if day_out:
            stored[day_key] = day_out
    return stored


def _drop_blank_stored_meals(stored_plan):
    """Remove empty meal strings left by older saves."""
    if not isinstance(stored_plan, dict):
        return {}
    cleaned_plan = {}
    for day_key, meals in stored_plan.items():
        if not isinstance(meals, dict):
            continue
        cleaned_day = {}
        for meal_type, value in meals.items():
            if meal_type not in MEAL_TYPES:
                continue
            text = str(value or '').strip()[:120]
            if text:
                cleaned_day[meal_type] = text
        if cleaned_day:
            cleaned_plan[day_key] = cleaned_day
    return cleaned_plan


def _get_meal_planner_data(week_start):
    stored_plan = AppSetting.get('meal_planner_plan_json', '{}')
    stored_recurring = AppSetting.get('meal_planner_recurring_json', '{}')
    stored_suggestions = AppSetting.get('meal_planner_suggestions_json', '[]')

    try:
        raw_plan = _json.loads(stored_plan)
    except Exception:
        raw_plan = {}

    try:
        raw_recurring = _json.loads(stored_recurring)
    except Exception:
        raw_recurring = {}

    try:
        raw_suggestions = _json.loads(stored_suggestions)
    except Exception:
        raw_suggestions = []

    recurring = _normalize_meal_recurring(raw_recurring)
    plan = _merge_meal_plan_with_recurring(raw_plan, recurring, week_start)

    suggestions = []
    if isinstance(raw_suggestions, list):
        seen = set()
        for item in raw_suggestions:
            text = str(item).strip()[:80]
            if text and text.lower() not in seen:
                suggestions.append(text)
                seen.add(text.lower())

    if not suggestions:
        suggestions = ['Pancakes', 'Sandwiches', 'Spaghetti Bolognese', 'Tacos', 'Stir Fry']

    return plan, suggestions, recurring


def _build_meal_week_days(week_start):
    return [
        {
            'date_iso': (week_start + timedelta(days=offset)).isoformat(),
            'day_short': (week_start + timedelta(days=offset)).strftime('%a'),
            'day_full': (week_start + timedelta(days=offset)).strftime('%A'),
            'date_label': (week_start + timedelta(days=offset)).strftime('%d %b'),
        }
        for offset in range(7)
    ]


# Bundled store logos. A save used to keep only the first 16 characters of an
# icon, and both of these paths start with that exact prefix, so the next
# rename, add, or icon change stored "/static/images/" and the logo broke.
_STORE_LOGO_RE = re.compile(r'^/static/images/rewards/[a-z0-9_]+\.svg$')
_STORE_LOGO_BY_ID = {
    'aldi': '/static/images/rewards/store_aldi.svg',
    'woolworths': '/static/images/rewards/store_woolworths.svg',
}
_TRUNCATED_STORE_LOGO = '/static/images/'


def _clean_store_icon(icon, store_id=''):
    """Keep a bundled logo path, or a short emoji. Restore logos a short save cut off."""
    store_id = str(store_id or '').strip().lower()
    raw = '🛒' if icon is None else str(icon).strip() or '🛒'
    if _STORE_LOGO_RE.fullmatch(raw) and len(raw) <= 80:
        return raw
    if raw == _TRUNCATED_STORE_LOGO and store_id in _STORE_LOGO_BY_ID:
        return _STORE_LOGO_BY_ID[store_id]
    if raw.startswith('/'):
        return '🛒'
    return raw[:16]


def _get_shopping_stores():
    try:
        raw = _json.loads(AppSetting.get('shopping_stores_json', '[]'))
    except Exception:
        raw = []
    stores = raw if isinstance(raw, list) else []
    defaults = [
        {'id': 'aldi', 'name': 'Aldi', 'icon': _STORE_LOGO_BY_ID['aldi']},
        {'id': 'woolworths', 'name': 'Woolworths', 'icon': _STORE_LOGO_BY_ID['woolworths']},
    ]
    if not stores:
        stores = [dict(store) for store in defaults]
    for s in stores:
        if isinstance(s, dict):
            s['icon'] = _clean_store_icon(s.get('icon'), s.get('id', ''))
    return stores


def _get_shopping_data():
    try:
        raw_ing = _json.loads(AppSetting.get('meal_ingredients_json', '{}'))
    except Exception:
        raw_ing = {}
    try:
        raw_list = _json.loads(AppSetting.get('shopping_list_json', '{}'))
    except Exception:
        raw_list = {}
    try:
        raw_images = _json.loads(AppSetting.get('meal_images_json', '{}'))
    except Exception:
        raw_images = {}

    ingredients = raw_ing if isinstance(raw_ing, dict) else {}
    checked = raw_list.get('checked', {}) if isinstance(raw_list, dict) else {}
    general = raw_list.get('general', []) if isinstance(raw_list, dict) else []
    hidden = raw_list.get('hidden', {}) if isinstance(raw_list, dict) else {}
    active = raw_list.get('active', []) if isinstance(raw_list, dict) else []
    meal_order = raw_list.get('meal_order', []) if isinstance(raw_list, dict) else []
    archived = raw_list.get('archived', []) if isinstance(raw_list, dict) else []
    stores = _get_shopping_stores()
    meal_images = raw_images if isinstance(raw_images, dict) else {}
    return (
        ingredients,
        checked if isinstance(checked, dict) else {},
        general if isinstance(general, list) else [],
        hidden if isinstance(hidden, dict) else {},
        active if isinstance(active, list) else [],
        stores,
        meal_images,
        meal_order if isinstance(meal_order, list) else [],
        archived if isinstance(archived, list) else [],
    )


def _get_meal_social():
    try:
        raw = _json.loads(AppSetting.get('meal_social_json', '{}'))
    except Exception:
        raw = {}
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for meal_name, entry in raw.items():
        key = str(meal_name).strip().lower()[:80]
        if not key or not isinstance(entry, dict):
            continue
        comments = []
        raw_comments = entry.get('comments', [])
        if isinstance(raw_comments, list):
            seen_ids = set()
            for comment in raw_comments:
                if not isinstance(comment, dict):
                    continue
                cid = re.sub(r'[^a-z0-9]', '', str(comment.get('id', '')).strip().lower())[:24]
                text = str(comment.get('text', '')).strip()[:500]
                author = str(comment.get('author', '')).strip()[:50]
                created_at = str(comment.get('created_at', '')).strip()[:40]
                if not cid or not text or cid in seen_ids:
                    continue
                comments.append({
                    'id': cid,
                    'author': author or 'Family',
                    'text': text,
                    'created_at': created_at,
                })
                seen_ids.add(cid)
        votes = {}
        raw_votes = entry.get('votes', {})
        if isinstance(raw_votes, dict):
            for voter, vote in raw_votes.items():
                name = str(voter).strip()[:50]
                choice = str(vote).strip().lower()
                if name and choice in ('like', 'dislike'):
                    votes[name] = choice
        cleaned[key] = {'comments': comments, 'votes': votes}
    return cleaned


def _save_meal_social(data):
    AppSetting.set('meal_social_json', _json.dumps(data if isinstance(data, dict) else {}))


def _family_member_names():
    return {person.name.strip(): person.name.strip() for person in Person.query.all() if person.name and person.name.strip()}


def _canonical_family_name(raw_name):
    name = str(raw_name or '').strip()[:50]
    if not name:
        return None
    members = _family_member_names()
    if name in members:
        return members[name]
    lowered = name.lower()
    for original in members:
        if original.lower() == lowered:
            return original
    return None


def _meal_social_entry(store, meal_key):
    key = str(meal_key).strip().lower()[:80]
    entry = store.get(key)
    if not isinstance(entry, dict):
        entry = {'comments': [], 'votes': {}}
    if not isinstance(entry.get('comments'), list):
        entry['comments'] = []
    if not isinstance(entry.get('votes'), dict):
        entry['votes'] = {}
    store[key] = entry
    return key, entry


def _normalize_color_value(color_value):
    if not color_value:
        return None
    value = color_value.strip().lower()
    named_google_colors = {
        'lavender': '#7986cb',
        'sage': '#33b679',
        'grape': '#8e24aa',
        'flamingo': '#e67c73',
        'banana': '#f6bf26',
        'tangerine': '#f4511e',
        'peacock': '#039be5',
        'graphite': '#616161',
        'blueberry': '#3f51b5',
        'basil': '#0b8043',
        'tomato': '#d50000',
        'yellow': '#f6bf26',
        'purple': '#8e24aa',
        'blue': '#4285f4',
        'green': '#33b679',
        'red': '#d50000',
    }
    if value in named_google_colors:
        return named_google_colors[value]
    if re.match(r'^#[0-9a-f]{6}$', value):
        return value
    if re.match(r'^[0-9a-f]{6}$', value):
        return f'#{value}'
    return None


def _parse_manual_color_rules(raw_rules):
    rules = []
    if not raw_rules:
        return rules

    for line in raw_rules.splitlines():
        entry = line.strip()
        if not entry or entry.startswith('#'):
            continue
        if '=' not in entry:
            continue
        keyword, color_value = entry.split('=', 1)
        keyword = keyword.strip().lower()
        normalized_color = _normalize_color_value(color_value)
        if keyword and normalized_color:
            rules.append((keyword, normalized_color))
    return rules


def _get_gcal_service_account_info():
    """Returns (client_email, file_path) if a valid SA key exists, else (None, None)."""
    sa_path = os.path.join(current_app.instance_path, 'gcal_service_account.json')
    if not os.path.exists(sa_path):
        return None, None
    try:
        with open(sa_path) as f:
            data = _json.load(f)
        email = data.get('client_email', '')
        return (email, sa_path) if email else (None, None)
    except Exception:
        return None, None


def fetch_google_calendar_events(app_timezone):
    if not is_google_calendar_feature_enabled():
        return [], None

    google_calendar_enabled = AppSetting.get('google_calendar_enabled', 'false') == 'true'
    if not google_calendar_enabled:
        return [], None

    calendar_id_raw = AppSetting.get('google_calendar_id', '').strip()
    calendar_ids = [part.strip() for part in re.split(r'[,;\n\r]+', calendar_id_raw) if part.strip()]
    manual_color_rules_raw = AppSetting.get('google_calendar_color_rules', '')
    manual_color_rules = _parse_manual_color_rules(manual_color_rules_raw)
    max_results = _safe_int(AppSetting.get('google_calendar_max_results', '8'), 8, 1, 100)
    days_ahead = _safe_int(AppSetting.get('google_calendar_days_ahead', '14'), 14, 1, 60)
    refresh_minutes = _safe_int(AppSetting.get('google_calendar_refresh_minutes', '10'), 10, 1, 60)

    sa_email, sa_path = _get_gcal_service_account_info()
    using_sa = bool(sa_email and sa_path and _GOOGLE_AUTH_AVAILABLE)
    api_key = AppSetting.get('google_calendar_api_key', '').strip()

    if not calendar_ids:
        return [], 'Calendar ID is missing. Configure it in Settings → Google Calendar.'
    if not using_sa and not api_key:
        return [], 'No authentication configured. Upload a Service Account key in Settings → Google Calendar.'

    now_utc = datetime.now(timezone.utc)
    cache_key = (sa_email if using_sa else api_key, tuple(calendar_ids), max_results, days_ahead, app_timezone)
    if (
        GOOGLE_CALENDAR_CACHE['cache_key'] == cache_key
        and GOOGLE_CALENDAR_CACHE['expires_at']
        and GOOGLE_CALENDAR_CACHE['expires_at'] > now_utc
    ):
        return GOOGLE_CALENDAR_CACHE['events'], GOOGLE_CALENDAR_CACHE['error']

    try:
        tzinfo = ZoneInfo(app_timezone)
    except Exception:
        tzinfo = timezone.utc

    try:
        time_min = now_utc.replace(microsecond=0).isoformat().replace('+00:00', 'Z')
        time_max = (now_utc + timedelta(days=days_ahead)).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
        per_calendar_max = max(max_results, 10)

        request_headers = None
        auth_params = {}
        if using_sa:
            credentials = _gsa.Credentials.from_service_account_file(
                sa_path,
                scopes=['https://www.googleapis.com/auth/calendar.readonly'],
            )
            credentials.refresh(_GoogleRequest())
            request_headers = {'Authorization': f'Bearer {credentials.token}'}
        else:
            auth_params['key'] = api_key

        dynamic_event_palette = {}
        dynamic_calendar_palette = {}
        try:
            colors_response = requests.get(
                'https://www.googleapis.com/calendar/v3/colors',
                params=auth_params,
                headers=request_headers,
                timeout=8,
            )
            if colors_response.ok:
                colors_payload = colors_response.json()
                dynamic_event_palette = {
                    str(color_key): color_value.get('background')
                    for color_key, color_value in colors_payload.get('event', {}).items()
                    if color_value.get('background')
                }
                dynamic_calendar_palette = {
                    str(color_key): color_value.get('background')
                    for color_key, color_value in colors_payload.get('calendar', {}).items()
                    if color_value.get('background')
                }
        except Exception:
            pass

        events = []
        calendar_failures = []

        for calendar_id in calendar_ids:
            encoded_calendar_id = quote(calendar_id, safe='')
            event_params = {
                'singleEvents': 'true',
                'orderBy': 'startTime',
                'timeMin': time_min,
                'timeMax': time_max,
                'maxResults': per_calendar_max,
            }
            event_params.update(auth_params)

            calendar_default_color = '#4285f4'
            calendar_summary = calendar_id

            try:
                calendar_list_url = f"https://www.googleapis.com/calendar/v3/users/me/calendarList/{encoded_calendar_id}"
                list_response = requests.get(calendar_list_url, params=auth_params, headers=request_headers, timeout=8)
                if list_response.ok:
                    calendar_meta = list_response.json()
                    calendar_summary = calendar_meta.get('summaryOverride') or calendar_meta.get('summary') or calendar_summary
                    if calendar_meta.get('backgroundColor'):
                        calendar_default_color = calendar_meta.get('backgroundColor')
                    elif calendar_meta.get('colorId'):
                        cal_color_id = str(calendar_meta.get('colorId'))
                        calendar_default_color = dynamic_calendar_palette.get(cal_color_id) or _google_event_color_hex(cal_color_id)
                else:
                    calendar_meta_url = f"https://www.googleapis.com/calendar/v3/calendars/{encoded_calendar_id}"
                    meta_response = requests.get(calendar_meta_url, params=auth_params, headers=request_headers, timeout=8)
                    if meta_response.ok:
                        calendar_meta = meta_response.json()
                        calendar_summary = calendar_meta.get('summary') or calendar_summary
                        if calendar_meta.get('backgroundColor'):
                            calendar_default_color = calendar_meta.get('backgroundColor')
                        elif calendar_meta.get('colorId'):
                            cal_color_id = str(calendar_meta.get('colorId'))
                            calendar_default_color = dynamic_calendar_palette.get(cal_color_id) or _google_event_color_hex(cal_color_id)
            except Exception:
                pass

            events_url = f"https://www.googleapis.com/calendar/v3/calendars/{encoded_calendar_id}/events"
            try:
                response = requests.get(events_url, params=event_params, headers=request_headers, timeout=8)
                response.raise_for_status()
                payload = response.json()
                raw_events = payload.get('items', [])
            except Exception as exc:
                status_code = getattr(getattr(exc, 'response', None), 'status_code', None)
                if status_code == 404:
                    calendar_failures.append(f"{calendar_summary}: not found or not shared")
                elif status_code == 403:
                    calendar_failures.append(f"{calendar_summary}: access denied")
                else:
                    calendar_failures.append(f"{calendar_summary}: {exc}")
                continue

            for event in raw_events:
                if event.get('status') == 'cancelled':
                    continue

                title = event.get('summary') or 'Untitled event'
                location = event.get('location') or ''
                html_link = event.get('htmlLink') or ''
                start_obj = event.get('start', {})
                end_obj = event.get('end', {})
                event_color_id = event.get('colorId')
                if event_color_id is not None:
                    event_color_id = str(event_color_id)
                event_color = dynamic_event_palette.get(event_color_id) if event_color_id else None
                if not event_color and event_color_id:
                    event_color = _google_event_color_hex(event_color_id)
                if not event_color:
                    event_color = calendar_default_color

                event_match_text = f"{title} {location} {calendar_summary}".lower()
                for keyword, override_color in manual_color_rules:
                    if keyword in event_match_text:
                        event_color = override_color
                        break

                if start_obj.get('date'):
                    start_date = datetime.fromisoformat(start_obj['date']).date()
                    start_display = start_date.strftime('%a %d %b %Y')
                    all_day = True
                    start_time_display = 'All day'
                    start_time_sort = '00:00'
                    end_time_display = ''
                    end_date_raw = end_obj.get('date')
                    duration_display = 'All day'
                    start_minutes = 0
                    duration_minutes = 24 * 60
                    if end_date_raw:
                        try:
                            end_date = datetime.fromisoformat(end_date_raw).date()
                            day_span = max((end_date - start_date).days, 1)
                            if day_span > 1:
                                duration_display = f'{day_span} days'
                        except ValueError:
                            pass
                elif start_obj.get('dateTime'):
                    start_dt = datetime.fromisoformat(start_obj['dateTime'].replace('Z', '+00:00')).astimezone(tzinfo)
                    start_display = _format_event_datetime(start_dt)
                    all_day = False
                    start_date = start_dt.date()
                    start_time_display = start_dt.strftime('%I:%M %p').lstrip('0')
                    start_time_sort = start_dt.strftime('%H:%M')
                    start_minutes = start_dt.hour * 60 + start_dt.minute
                    duration_display = ''
                    duration_minutes = 60
                    end_time_display = ''
                    if end_obj.get('dateTime'):
                        end_dt = datetime.fromisoformat(end_obj['dateTime'].replace('Z', '+00:00')).astimezone(tzinfo)
                        end_time_display = end_dt.strftime('%I:%M %p').lstrip('0')
                        duration_minutes = max(int((end_dt - start_dt).total_seconds() // 60), 15)
                        duration_display = _format_duration_minutes(duration_minutes)
                else:
                    continue

                events.append({
                    'title': title,
                    'location': location,
                    'html_link': html_link,
                    'start_display': start_display,
                    'start_time_display': start_time_display,
                    'start_time_sort': start_time_sort,
                    'start_date_iso': start_date.isoformat(),
                    'weekday_name': start_date.strftime('%A'),
                    'weekday_short': start_date.strftime('%a'),
                    'all_day': all_day,
                    'end_time_display': end_time_display,
                    'duration_display': duration_display,
                    'start_minutes': start_minutes,
                    'duration_minutes': duration_minutes,
                    'color': event_color,
                    'color_tint': _hex_to_rgba(event_color, 0.20),
                })

        events.sort(key=lambda item: (item.get('start_date_iso', ''), item.get('start_time_sort', '00:00')))
        events = events[:max_results]

        combined_error = None
        if calendar_failures and not events:
            combined_error = 'Unable to load Google Calendar events: ' + '; '.join(calendar_failures)
            if using_sa and sa_email:
                combined_error += f'. Share each calendar with {sa_email} and use exact Calendar ID from Google Calendar → Settings and sharing → Integrate calendar.'
        elif calendar_failures:
            combined_error = 'Some calendars could not be loaded: ' + '; '.join(calendar_failures)
            if using_sa and sa_email:
                combined_error += f'. For failed calendars, share with {sa_email} and verify the exact Calendar ID.'

        GOOGLE_CALENDAR_CACHE['cache_key'] = cache_key
        GOOGLE_CALENDAR_CACHE['events'] = events
        GOOGLE_CALENDAR_CACHE['error'] = combined_error
        GOOGLE_CALENDAR_CACHE['expires_at'] = now_utc + timedelta(minutes=refresh_minutes)
        return events, combined_error
    except Exception as exc:
        GOOGLE_CALENDAR_CACHE['cache_key'] = cache_key
        GOOGLE_CALENDAR_CACHE['events'] = []
        GOOGLE_CALENDAR_CACHE['error'] = f'Unable to load Google Calendar events: {exc}'
        GOOGLE_CALENDAR_CACHE['expires_at'] = now_utc + timedelta(minutes=refresh_minutes)
        return [], GOOGLE_CALENDAR_CACHE['error']

@routes_bp.route('/settings/notification', methods=['GET', 'POST'])
def settings_notification():
    _page_guard = _adult_page_required()
    if _page_guard:
        return _page_guard
    family = Person.query.order_by(Person.id).all()
    gotify_url = AppSetting.get('gotify_url', '')
    gotify_token = AppSetting.get('gotify_token', '')
    gotify_notify_people = AppSetting.get('gotify_notify_people', '')
    gotify_notify_people = gotify_notify_people.split(',') if gotify_notify_people else []
    gotify_notify_chores_completed = AppSetting.get('gotify_notify_chores_completed', 'false') == 'true'
    gotify_notify_rewards_added = AppSetting.get('gotify_notify_rewards_added', 'false') == 'true'
    gotify_notify_rewards_redeemed = AppSetting.get('gotify_notify_rewards_redeemed', 'false') == 'true'
    gotify_notify_due_chores_expired = AppSetting.get('gotify_notify_due_chores_expired', 'false') == 'true'
    gotify_error = None
    gotify_success = None
    if request.method == 'POST':
        gotify_url = request.form.get('gotify_url', '').strip()
        gotify_token = request.form.get('gotify_token', '').strip()
        gotify_notify_people = request.form.getlist('gotify_notify_people')
        gotify_notify_chores_completed = bool(request.form.get('gotify_notify_chores_completed'))
        gotify_notify_rewards_added = bool(request.form.get('gotify_notify_rewards_added'))
        gotify_notify_rewards_redeemed = bool(request.form.get('gotify_notify_rewards_redeemed'))
        gotify_notify_due_chores_expired = bool(request.form.get('gotify_notify_due_chores_expired'))
        try:
            AppSetting.set('gotify_url', gotify_url)
            AppSetting.set('gotify_token', gotify_token)
            AppSetting.set('gotify_notify_people', ','.join(gotify_notify_people))
            AppSetting.set('gotify_notify_chores_completed', 'true' if gotify_notify_chores_completed else 'false')
            AppSetting.set('gotify_notify_rewards_added', 'true' if gotify_notify_rewards_added else 'false')
            AppSetting.set('gotify_notify_rewards_redeemed', 'true' if gotify_notify_rewards_redeemed else 'false')
            AppSetting.set('gotify_notify_due_chores_expired', 'true' if gotify_notify_due_chores_expired else 'false')
            gotify_success = 'Notification settings saved.'
        except Exception as e:
            gotify_error = f'Error saving settings: {e}'
    # Re-fetch values after save
    gotify_url = AppSetting.get('gotify_url', '')
    gotify_token = AppSetting.get('gotify_token', '')
    gotify_notify_people = AppSetting.get('gotify_notify_people', '')
    gotify_notify_people = gotify_notify_people.split(',') if gotify_notify_people else []
    gotify_notify_chores_completed = AppSetting.get('gotify_notify_chores_completed', 'false') == 'true'
    gotify_notify_rewards_added = AppSetting.get('gotify_notify_rewards_added', 'false') == 'true'
    gotify_notify_rewards_redeemed = AppSetting.get('gotify_notify_rewards_redeemed', 'false') == 'true'
    gotify_notify_due_chores_expired = AppSetting.get('gotify_notify_due_chores_expired', 'false') == 'true'
    return render_template(
        'settings_notification.html',
        family=family,
        gotify_url=gotify_url,
        gotify_token=gotify_token,
        gotify_notify_people=gotify_notify_people,
        gotify_notify_chores_completed=gotify_notify_chores_completed,
        gotify_notify_rewards_added=gotify_notify_rewards_added,
        gotify_notify_rewards_redeemed=gotify_notify_rewards_redeemed,
        gotify_notify_due_chores_expired=gotify_notify_due_chores_expired,
        gotify_error=gotify_error,
        gotify_success=gotify_success
    )

# Audio Settings Page
@routes_bp.route('/settings/audio', methods=['GET'])
def settings_audio():
    """Render the audio settings page with navigation pane."""
    _page_guard = _adult_page_required()
    if _page_guard:
        return _page_guard
    return render_template('settings_audio.html')

# Quiz Questions Settings Page
@routes_bp.route('/settings/quiz', methods=['GET', 'POST'])
def settings_quiz():
    """Render and save the bonus quiz questions from a dedicated settings page."""
    _page_guard = _adult_page_required()
    if _page_guard:
        return _page_guard
    error = None
    success = None
    if request.method == 'POST':
        raw = request.form.get('quiz_questions_json', '')
        try:
            data = _json.loads(raw) if raw else []
            if not isinstance(data, list):
                raise ValueError('Expected a list of questions')
            cleaned = [_normalise_quiz_question(q) for q in data]
            save_quiz_questions(cleaned)
            log_activity('settings_updated', 'Quiz questions were updated')
            success = f'Saved {len(cleaned)} quiz question(s).'
        except ValueError as e:
            error = str(e)
        except Exception as e:
            error = f'Could not save quiz questions: {e}'
    questions = load_quiz_questions()
    return render_template(
        'settings_quiz.html',
        quiz_questions=questions,
        error=error,
        success=success,
    )

# Extra Chores catalog
@routes_bp.route('/settings/extras', methods=['GET', 'POST'])
def settings_extras():
    """Parent-editable catalog of optional extra chores kids can claim to earn more."""
    _page_guard = _adult_page_required()
    if _page_guard:
        return _page_guard
    error = None
    success = None
    if request.method == 'POST':
        if not session.get('adult_mode', False):
            error = 'Adult mode is required to edit extra chores.'
        else:
            raw = request.form.get('extra_chores_json', '')
            try:
                data = _json.loads(raw) if raw else []
                if not isinstance(data, list):
                    raise ValueError('Expected a list of extra chores')
                cleaned = []
                seen = set()
                for index, item in enumerate(data):
                    extra = _normalise_extra_chore(item, sort_order=index)
                    if not extra or extra['id'] in seen:
                        continue
                    seen.add(extra['id'])
                    cleaned.append(extra)
                if not cleaned:
                    raise ValueError('Add at least one extra chore')
                _raise_catalog_screen_time(cleaned)
                _save_extra_chores(cleaned)
                log_activity('settings_updated', f'Extra chore catalog updated ({len(cleaned)} items)')
                success = f'Saved {len(cleaned)} extra chore(s).'
            except ValueError as e:
                error = str(e)
            except Exception as e:
                error = f'Could not save extra chores: {e}'
    extras = _get_extra_chores()
    reward_system = AppSetting.get_reward_system()
    return render_template(
        'settings_extras.html',
        extra_chores=extras,
        reward_system=reward_system,
        error=error,
        success=success,
    )


@routes_bp.route('/api/extra_chores', methods=['GET'])
def api_extra_chores():
    if not session.get('authenticated', False):
        return jsonify({'success': False, 'error': 'Login required'}), 401
    person_id = request.args.get('person_id', type=int)
    extras = _get_extra_chores()
    if person_id:
        person = Person.query.get(person_id)
        if not person:
            return jsonify({'success': False, 'error': 'Person not found'}), 404
        extras = _extras_for_person(person)
    return jsonify({'success': True, 'extras': extras})


@routes_bp.route('/api/extra_chores/claim', methods=['POST'])
def api_extra_chores_claim():
    if not session.get('authenticated', False) and not _write_key_request():
        return jsonify({'success': False, 'error': 'Login required'}), 401
    try:
        data = request.get_json() or {}
        extra_id = re.sub(r'[^a-z0-9]', '', str(data.get('extra_id', '')).strip().lower())[:32]
        person_id = data.get('person_id')
        try:
            person_id = int(person_id)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'person_id required'}), 400
        if not extra_id:
            return jsonify({'success': False, 'error': 'extra_id required'}), 400

        person = Person.query.get(person_id)
        if not person:
            return jsonify({'success': False, 'error': 'Person not found'}), 404

        extras = _get_extra_chores()
        extra = next((e for e in extras if e['id'] == extra_id), None)
        if not extra or not extra.get('enabled', True):
            return jsonify({'success': False, 'error': 'That extra chore is not available'}), 404
        if not _extra_matches_age(extra, _person_age_value(person)):
            return jsonify({'success': False, 'error': 'That extra chore is for a different age'}), 403

        open_extras = Chore.query.filter_by(
            assigned_to_id=person.id,
            is_extra=True,
            completed=False,
            deleted=False,
        ).all()
        if any((c.extra_id or '') == extra_id for c in open_extras):
            return jsonify({'success': False, 'error': 'That extra is already on their list'}), 409
        if len(open_extras) >= 3:
            return jsonify({'success': False, 'error': 'Finish an extra first — max 3 at a time'}), 400

        reward_system = AppSetting.get_reward_system()
        stored_points = extra['points']
        screen_minutes = extra_chore_screen_minutes(extra['points'])
        if reward_system == 'tech_time':
            stored_points = screen_minutes
        new_chore = Chore(
            title=extra['title'],
            assigned_to=person.name,
            assigned_to_id=person.id,
            points=stored_points,
            is_daily=False,
            completed=False,
            date_completed=None,
            due_date=None,
            due_datetime=None,
            days_of_week=None,
            icon=extra.get('icon') or None,
            is_extra=True,
            extra_id=extra['id'],
        )
        db.session.add(new_chore)
        db.session.commit()
        if reward_system == 'tech_time':
            worth = f"{stored_points} minutes"
        else:
            worth = str(stored_points)
        log_activity(
            'chore_added',
            f"Extra chore '{extra['title']}' worth {worth} was claimed by {person.name}",
            user_name=person.name,
        )
        return jsonify({
            'success': True,
            'chore_id': new_chore.id,
            'title': extra['title'],
            'points': stored_points,
            'screen_minutes': screen_minutes,
            'icon': extra.get('icon') or '',
            'assigned_to': person.name,
            'person_id': person.id,
            'is_extra': True,
            'extra_id': extra['id'],
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 400


# ── Screensaver / Photo Slideshow ──────────────────────────────────────────────
SCREENSAVER_UPLOAD_SUBDIR = 'screensaver'
SCREENSAVER_IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.gif', '.webp')
SCREENSAVER_VIDEO_EXTS = ('.mp4', '.webm', '.mov', '.m4v', '.ogv')
SCREENSAVER_ALLOWED_EXTS = SCREENSAVER_IMAGE_EXTS + SCREENSAVER_VIDEO_EXTS
SCREENSAVER_TRANSITIONS = ('fade', 'crossfade', 'slide', 'kenburns', 'none')
SCREENSAVER_ORDERS = ('sequential', 'shuffle')
SCREENSAVER_DEFAULTS = {
    'screensaver_enabled': 'false',
    'screensaver_idle_timeout': '180',
    'screensaver_slide_duration': '8',
    'screensaver_transition': 'kenburns',
    'screensaver_order': 'shuffle',
    'screensaver_overlay_clock': 'true',
    'screensaver_overlay_chores': 'false',
    # Photos only, no slide animation. For the weak kitchen calendar.
    'screensaver_lite': 'false',
}


def _screensaver_upload_folder():
    folder = os.path.join(current_app.root_path, 'static', 'uploads', SCREENSAVER_UPLOAD_SUBDIR)
    os.makedirs(folder, exist_ok=True)
    return folder


def _get_screensaver_photos():
    try:
        photos = _json.loads(AppSetting.get('screensaver_photos_json', '[]'))
    except Exception:
        photos = []
    return photos if isinstance(photos, list) else []


def _save_screensaver_photos(photos):
    AppSetting.set('screensaver_photos_json', _json.dumps(photos))


@contextmanager
def _screensaver_mutation():
    """One writer at a time, including across gunicorn workers.

    The list and the files have to change together. A config poll used to
    re-add a file that was still on disk after its list entry had been removed.
    """
    folder = _screensaver_upload_folder()
    fd = os.open(os.path.join(folder, '.lock'), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield folder
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _screensaver_basename(raw):
    """Last path segment, without rewriting spaces or unicode.

    secure_filename turns "family photo.jpg" into "family_photo.jpg", which
    then does not match the stored name and the delete returns file-not-found
    while the picture stays on screen.
    """
    if not isinstance(raw, str):
        return ''
    name = unquote(raw.strip())
    if '://' in name:
        name = name.split('://', 1)[-1]
        name = name.split('/', 1)[-1] if '/' in name else name
    name = name.split('?', 1)[0].split('#', 1)[0]
    name = name.replace('\\', '/').rsplit('/', 1)[-1].strip()
    if not name or name in ('.', '..') or name.startswith('.'):
        return ''
    if '\x00' in name or '/' in name or '\\' in name:
        return ''
    if filename_has_executable_extension(name):
        return ''
    return name


def _screensaver_names_match(stored, requested):
    left = _screensaver_basename(stored) if isinstance(stored, str) else ''
    right = _screensaver_basename(requested) if isinstance(requested, str) else ''
    if not left or not right:
        return False
    if left == right or left.lower() == right.lower():
        return True
    secured_left = secure_filename(left)
    secured_right = secure_filename(right)
    return bool(secured_left and secured_right and secured_left.lower() == secured_right.lower())


def _safe_media_path(folder, filename):
    name = _screensaver_basename(filename)
    if not name:
        return None
    folder_real = os.path.realpath(folder)
    path = os.path.realpath(os.path.join(folder_real, name))
    if path != folder_real and not path.startswith(folder_real + os.sep):
        return None
    return path


def _remove_media_file(folder, filename):
    """Delete one screensaver file. A file that is already gone is success."""
    path = _safe_media_path(folder, filename)
    if path is None:
        return False
    if not os.path.lexists(path):
        return True
    try:
        os.remove(path)
    except OSError:
        return False
    return not os.path.lexists(path)


def _load_removed_names(folder):
    path = os.path.join(folder, '.removed.json')
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = _json.load(handle)
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [name for name in data if isinstance(name, str) and name]


def _save_removed_names(folder, names):
    unique = []
    seen = set()
    for name in names:
        cleaned = _screensaver_basename(name)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        unique.append(cleaned)
    unique = unique[-200:]
    path = os.path.join(folder, '.removed.json')
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as handle:
            _json.dump(unique, handle)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _remember_removed(folder, names):
    current = _load_removed_names(folder)
    _save_removed_names(folder, current + list(names))


def _is_removed_name(filename, removed):
    return any(_screensaver_names_match(filename, name) for name in removed)


def _prune_missing_entries(photos, folder):
    """Drop list entries whose files are already gone."""
    kept = []
    changed = False
    for photo in photos:
        if not isinstance(photo, dict):
            changed = True
            continue
        filename = photo.get('filename') or ''
        path = _safe_media_path(folder, filename)
        if path and os.path.isfile(path):
            kept.append(photo)
        else:
            changed = True
    return kept, changed


def _sync_screensaver_photos_unlocked(folder, adopt=True):
    """Drop dangling list entries, then adopt new files in the folder.

    Adopt is how a file copied into the folder (FTP) joins the slideshow.
    Names recorded in .removed.json are not adopted, so a picture that was
    removed cannot come back on the next config poll. The file is left on
    disk until Scan Folder, which clears that record and picks it up again.
    """
    photos, changed = _prune_missing_entries(_get_screensaver_photos(), folder)
    removed_left = _load_removed_names(folder)
    if adopt:
        known = {p.get('filename') for p in photos}
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        for filename in sorted(names):
            if filename.startswith('.'):
                continue
            ext = os.path.splitext(filename)[1].lower()
            if (
                filename_has_executable_extension(filename)
                or ext not in SCREENSAVER_ALLOWED_EXTS
                or filename in known
                or _is_removed_name(filename, removed_left)
            ):
                continue
            photos.append({'filename': filename, 'uploaded_at': datetime.utcnow().isoformat()})
            known.add(filename)
            changed = True
    if changed:
        _save_screensaver_photos(photos)
    return photos


def _sync_screensaver_photos():
    """Drop missing files from the saved list and pick up new images/videos in the folder."""
    with _screensaver_mutation() as folder:
        return _sync_screensaver_photos_unlocked(folder)


def _delete_screensaver_media(folder, requested):
    """Remove the file and the list entry together.

    A missing file still clears its list entry. A file with no list entry is
    still deleted. Both already gone is success, so a second tap does not
    report file-not-found while the card stays on screen.
    """
    photos, pruned = _prune_missing_entries(_get_screensaver_photos(), folder)
    matches = [p for p in photos if _screensaver_names_match(p.get('filename') or '', requested)]
    try:
        disk_names = [
            name for name in os.listdir(folder)
            if not name.startswith('.') and _screensaver_names_match(name, requested)
        ]
    except OSError:
        disk_names = []
    disk_names = [
        name for name in disk_names
        if os.path.splitext(name)[1].lower() in SCREENSAVER_ALLOWED_EXTS
        and not filename_has_executable_extension(name)
        and os.path.isfile(os.path.join(folder, name))
    ]
    if not matches and not disk_names:
        if pruned:
            _save_screensaver_photos(photos)
        return {
            'success': True,
            'photos': _screensaver_photo_urls(photos),
            'removed': False,
        }

    targets = []
    for photo in matches:
        name = photo.get('filename') or ''
        if name and name not in targets:
            targets.append(name)
    for name in disk_names:
        if name not in targets:
            targets.append(name)

    failed = [name for name in targets if not _remove_media_file(folder, name)]
    remaining = []
    for photo in photos:
        name = photo.get('filename') or ''
        if not _screensaver_names_match(name, requested):
            remaining.append(photo)
            continue
        path = _safe_media_path(folder, name)
        if path and os.path.isfile(path):
            remaining.append(photo)
    _save_screensaver_photos(remaining)
    if not failed:
        _remember_removed(folder, targets)
    removed = not failed
    payload = {
        'success': removed,
        'photos': _screensaver_photo_urls(remaining),
        'removed': removed,
    }
    if failed:
        payload['error'] = 'Could not delete the file'
    return payload


def _get_screensaver_settings():
    return {key: AppSetting.get(key, default) for key, default in SCREENSAVER_DEFAULTS.items()}


def _screensaver_photo_urls(photos):
    folder = _screensaver_upload_folder()
    urls = []
    for photo in photos:
        filename = photo.get('filename')
        if not filename:
            continue
        url = url_for('static', filename=f"uploads/{SCREENSAVER_UPLOAD_SUBDIR}/{filename}")
        version = ''
        path = os.path.join(folder, filename)
        try:
            version = str(int(os.path.getmtime(path)))
        except OSError:
            version = str(photo.get('uploaded_at') or '')
        if version:
            url = f'{url}?v={quote(version, safe="")}'
        urls.append(url)
    return urls


@routes_bp.route('/settings/screensaver', methods=['GET', 'POST'])
def settings_screensaver():
    """Render and save the screensaver / photo slideshow settings."""
    _page_guard = _adult_page_required()
    if _page_guard:
        return _page_guard
    error = None
    success = None
    if request.method == 'POST':
        try:
            idle_timeout = request.form.get('screensaver_idle_timeout', '180')
            slide_duration = request.form.get('screensaver_slide_duration', '8')
            transition = request.form.get('screensaver_transition', 'kenburns')
            order = request.form.get('screensaver_order', 'shuffle')
            AppSetting.set('screensaver_enabled', 'true' if request.form.get('screensaver_enabled') else 'false')
            AppSetting.set('screensaver_idle_timeout', idle_timeout if idle_timeout.isdigit() else '180')
            AppSetting.set('screensaver_slide_duration', slide_duration if slide_duration.isdigit() else '8')
            AppSetting.set('screensaver_transition', transition if transition in SCREENSAVER_TRANSITIONS else 'kenburns')
            AppSetting.set('screensaver_order', order if order in SCREENSAVER_ORDERS else 'shuffle')
            AppSetting.set('screensaver_overlay_clock', 'true' if request.form.get('screensaver_overlay_clock') else 'false')
            AppSetting.set('screensaver_overlay_chores', 'true' if request.form.get('screensaver_overlay_chores') else 'false')
            AppSetting.set('screensaver_lite', 'true' if request.form.get('screensaver_lite') else 'false')
            log_activity('settings_updated', 'Screensaver settings were updated')
            success = 'Screensaver settings saved.'
        except Exception as e:
            error = f'Could not save screensaver settings: {e}'
    photos = _sync_screensaver_photos()
    return render_template(
        'settings_screensaver.html',
        screensaver=_get_screensaver_settings(),
        photos=photos,
        photo_urls=_screensaver_photo_urls(photos),
        error=error,
        success=success,
    )


@routes_bp.route('/api/screensaver/config', methods=['GET'])
def api_screensaver_config():
    """Screensaver settings for a logged-in page. Photos and timing stay behind the session."""
    settings = _get_screensaver_settings()
    photos = _sync_screensaver_photos()
    return jsonify({
        'success': True,
        'enabled': settings['screensaver_enabled'] == 'true',
        'idle_timeout': int(settings['screensaver_idle_timeout']),
        'slide_duration': int(settings['screensaver_slide_duration']),
        'transition': settings['screensaver_transition'],
        'order': settings['screensaver_order'],
        'overlay_clock': settings['screensaver_overlay_clock'] == 'true',
        'overlay_chores': settings['screensaver_overlay_chores'] == 'true',
        'lite': settings.get('screensaver_lite') == 'true',
        'photos': _screensaver_photo_urls(photos),
    })


@routes_bp.route('/api/screensaver/chore_summary', methods=['GET'])
def api_screensaver_chore_summary():
    """Per-person remaining-chore breakdown plus the next few upcoming calendar events, for the screensaver overlay."""
    today = _family_today()
    family = Person.query.order_by(Person.order, Person.id).all()
    chores_today = Chore.query.filter(
        Chore.deleted == False,
        ((Chore.is_daily == False) | (Chore.due_date <= today))
    ).all()

    people = []
    for person in family:
        person_chores = [
            c for c in chores_today
            if c.assigned_to_id == person.id or (c.assigned_to and c.assigned_to == person.name)
        ]
        remaining_chores = [c for c in person_chores if not c.completed]
        remaining_chores.sort(key=lambda c: (c.due_date is None, c.due_date or today))
        avatar_url = url_for('static', filename=('uploads/' + person.avatar) if person.avatar else 'default_avatar.png')
        people.append({
            'name': person.name,
            'avatar': avatar_url,
            'color': person.color,
            'total': len(person_chores),
            'completed': len(person_chores) - len(remaining_chores),
            'remaining': len(remaining_chores),
            'chores': [c.title for c in remaining_chores[:6]],
            'tech_minutes': 0,
        })

    events = []
    try:
        timezone_name = AppSetting.get('timezone', 'UTC')
        all_events, _ = fetch_google_calendar_events(timezone_name)
        events = all_events[:3]
    except Exception:
        events = []

    reward_mode = AppSetting.get_reward_system()
    week_start = current_tech_week_start()
    balances = tech_time_balances([person.id for person in family], week_start)
    for row, person in zip(people, family):
        minutes = balances.get(person.id, 0)
        row['tech_minutes'] = minutes
        row['tech_time_display'] = format_tech_minutes(minutes)

    return jsonify({
        'success': True,
        'reward_mode': reward_mode,
        'tech_week_start': week_start.isoformat(),
        'people': people,
        'events': events,
    })


@routes_bp.route('/api/screensaver/upload', methods=['POST'])
def api_screensaver_upload():
    _guard = _adult_required()
    if _guard:
        return _guard
    files = [f for f in request.files.getlist('photos') if f and f.filename]
    if not files:
        single = request.files.get('photo')
        if single and single.filename:
            files = [single]
    if not files:
        return jsonify({'success': False, 'error': 'No files provided'}), 400
    added = 0
    with _screensaver_mutation() as upload_folder:
        photos = _get_screensaver_photos()
        for file in files:
            ext = safe_stored_extension(file.filename, SCREENSAVER_ALLOWED_EXTS)
            if not ext:
                continue
            unique_filename = f"ss_{uuid.uuid4().hex[:12]}{ext}"
            file.save(os.path.join(upload_folder, unique_filename))
            photos.append({'filename': unique_filename, 'uploaded_at': datetime.utcnow().isoformat()})
            added += 1
        if not added:
            return jsonify({'success': False, 'error': 'No valid files were uploaded (jpg, png, gif, webp, mp4, webm, mov)'}), 400
        _save_screensaver_photos(photos)
        photo_urls = _screensaver_photo_urls(photos)
    log_activity('settings_updated', f'{added} screensaver media file(s) uploaded')
    return jsonify({'success': True, 'photos': photo_urls, 'added': added})


@routes_bp.route('/api/screensaver/delete', methods=['POST'])
def api_screensaver_delete():
    _guard = _adult_required()
    if _guard:
        return _guard
    data = request.get_json(silent=True) or {}
    requested = _screensaver_basename(data.get('filename') or data.get('url') or '')
    if not requested:
        return jsonify({'success': False, 'error': 'filename required'}), 400
    with _screensaver_mutation() as folder:
        payload = _delete_screensaver_media(folder, requested)
    if payload.get('removed'):
        log_activity('settings_updated', 'A screensaver photo or video was removed')
    status = 200 if payload.get('success') else 500
    return jsonify(payload), status


@routes_bp.route('/api/screensaver/rescan', methods=['POST'])
def api_screensaver_rescan():
    """Pick up image/video files that were dropped directly into the screensaver upload
    folder (e.g. via FTP/file manager) instead of through the upload endpoint,
    so they show up in the slideshow without needing a uuid-prefixed filename."""
    _guard = _adult_required()
    if _guard:
        return _guard
    with _screensaver_mutation() as folder:
        # Scan Folder is the explicit way to bring a previously removed file back.
        _save_removed_names(folder, [])
        before = {p.get('filename') for p in _get_screensaver_photos()}
        photos = _sync_screensaver_photos_unlocked(folder)
    added = sum(1 for p in photos if p.get('filename') not in before)
    if added:
        log_activity('settings_updated', f'{added} screensaver media file(s) found by folder scan')
    return jsonify({'success': True, 'photos': _screensaver_photo_urls(photos), 'added': added})


@routes_bp.route('/api/screensaver/clear', methods=['POST'])
def api_screensaver_clear():
    _guard = _adult_required()
    if _guard:
        return _guard
    with _screensaver_mutation() as upload_folder:
        photos = _get_screensaver_photos()
        names = []
        for photo in photos:
            filename = photo.get('filename') or ''
            if filename and filename not in names:
                names.append(filename)
        try:
            present = os.listdir(upload_folder)
        except OSError:
            present = []
        for filename in present:
            if filename.startswith('.'):
                continue
            ext = os.path.splitext(filename)[1].lower()
            if ext not in SCREENSAVER_ALLOWED_EXTS or filename_has_executable_extension(filename):
                continue
            if filename not in names:
                names.append(filename)
        failed = []
        removed_ok = []
        for filename in names:
            if _remove_media_file(upload_folder, filename):
                removed_ok.append(filename)
            else:
                failed.append(filename)
        remaining = [
            {'filename': filename, 'uploaded_at': ''}
            for filename in failed
        ]
        _save_screensaver_photos(remaining)
        if removed_ok:
            _remember_removed(upload_folder, removed_ok)
        photo_urls = _screensaver_photo_urls(remaining)
    if not failed:
        log_activity('settings_updated', 'All screensaver media files were cleared')
    return jsonify({
        'success': not failed,
        'photos': photo_urls,
        'error': 'Could not delete every file' if failed else None,
    })


# API endpoint to list all image files in static/images (for the quiz editor)
@routes_bp.route('/api/images', methods=['GET'])
def list_images():
    images_dir = os.path.join(current_app.root_path, 'static', 'images')
    try:
        supported_exts = ('.jpg', '.jpeg', '.png', '.gif', '.webp')
        image_files = [
            '/static/images/' + f
            for f in os.listdir(images_dir)
            if f.lower().endswith(supported_exts)
        ]
        image_files.sort(key=str.lower)
        return jsonify({'success': True, 'images': image_files})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@routes_bp.route('/completed_chores_fragment')
def completed_chores_fragment():
    """
    Returns the rendered HTML for the completed chores list for the current day and user (if applicable).
    """
    from flask import render_template, session, g
    # You may need to adjust how you get the current user/family context
    # For now, assume all completed chores for today
    from datetime import datetime
    today = _family_today()
    # If you have user/family context, filter by that as well
    completed_chores = Chore.query.filter(
        Chore.completed == True,
        Chore.date_completed != None,
        Chore.date_completed >= today
    ).all()
    # You may need to pass other context variables (reward_system, etc.)
    reward_system = AppSetting.get('reward_system', 'points')
    return render_template('fragments/completed_chores_fragment.html', completed_chores=completed_chores, reward_system=reward_system)


@routes_bp.route('/add_reward', methods=['POST'])
def add_reward():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        if _write_key_request() and any(f and f.filename for f in request.files.values()):
            return jsonify({'success': False, 'error': 'File uploads are not available to the API key'}), 403
        if request.is_json:
            data = request.get_json() or {}
            title = data.get('title')
            points_required = data.get('points_required')
            assigned_to = data.get('assigned_to')
            description = data.get('description')
            image_url = data.get('image_url')
            stock_image_url = str(data.get('stock_image_url', '') or '').strip()
            reward_image_file = None
        else:
            title = request.form.get('title')
            points_required = request.form.get('points_required')
            assigned_to = request.form.get('assigned_to')
            description = request.form.get('description')
            image_url = request.form.get('image_url')
            stock_image_url = request.form.get('stock_image_url', '').strip()
            reward_image_file = request.files.get('reward_image_file')
        uploaded_image_url = None
        if reward_image_file and reward_image_file.filename:
            ext = safe_stored_extension(reward_image_file.filename, REWARD_IMAGE_EXTENSIONS)
            if not ext:
                return jsonify({
                    'success': False,
                    'error': 'Invalid image type. Use png, jpg, gif, or webp.',
                }), 400
            filename = f"reward_{uuid.uuid4().hex}{ext}"
            upload_folder = os.path.join(current_app.root_path, current_app.config.get('UPLOAD_FOLDER', UPLOAD_FOLDER), 'rewards')
            os.makedirs(upload_folder, exist_ok=True)
            file_path = os.path.join(upload_folder, filename)
            reward_image_file.save(file_path)
            uploaded_image_url = url_for('static', filename=f'uploads/rewards/{filename}')
        final_image_url = uploaded_image_url or stock_image_url or (image_url if image_url else None)
        if not title or not points_required or not assigned_to:
            return jsonify({'success': False, 'error': 'Missing required fields'}), 400
        person = Person.query.filter_by(name=assigned_to).first()
        assigned_to_id = person.id if person else None
        new_reward = Reward(
            title=title,
            points_required=float(points_required),
            assigned_to=assigned_to,
            assigned_to_id=assigned_to_id,
            image_url=final_image_url,
            description=description if description else None
        )
        db.session.add(new_reward)
        db.session.commit()
        log_activity('reward_added', f"Reward '{title}' worth {points_required} points was added for {assigned_to}", user_name=assigned_to)
        if request.is_json or _write_key_request():
            return jsonify({'success': True, 'reward_id': new_reward.id, 'title': new_reward.title})
        # --- Gotify notification for reward added ---
        gotify_notify_rewards_added = AppSetting.get('gotify_notify_rewards_added', 'false') == 'true'
        gotify_url = AppSetting.get('gotify_url', '')
        gotify_token = AppSetting.get('gotify_token', '')
        if gotify_notify_rewards_added and gotify_url and gotify_token:
            try:
                msg = f"Reward '{title}' worth {points_required} points was added for {assigned_to}."
                requests.post(
                    f"{gotify_url.rstrip('/')}/message?token={gotify_token}",
                    json={
                        "title": "Reward Added",
                        "message": msg,
                        "priority": 4
                    },
                    timeout=5
                )
            except Exception as e:
                print(f"[Gotify] Error sending reward added notification: {e}")
        return redirect(url_for('routes.index'))
    except Exception as e:
        db.session.rollback()
        print(f"[add_reward] Exception: {e}")
        log_activity('system_error', f"Error adding reward: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

@routes_bp.route('/edit_chore', methods=['POST'])
def edit_chore():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        if not request.is_json:
            return jsonify({'success': False, 'error': 'JSON required'}), 400
        data = request.get_json()
        chore_id = data.get('chore_id')
        title = data.get('title')
        assigned_to = data.get('assigned_to')
        points = float(data.get('points', 1))
        days_of_week = data.get('days_of_week', [])
        if not chore_id or not title or not assigned_to:
            return jsonify({'success': False, 'error': 'Missing required fields'}), 400
        chore = Chore.query.get(chore_id)
        if not chore:
            return jsonify({'success': False, 'error': 'Chore not found'}), 404
        chore.title = title
        chore.assigned_to = assigned_to
        # Update assigned_to_id based on assigned_to name
        person = Person.query.filter_by(name=assigned_to).first()
        chore.assigned_to_id = person.id if person else None
        if chore.is_extra and AppSetting.get_reward_system() == 'tech_time':
            points = float(extra_chore_screen_minutes(points))
        chore.points = points
        icon = data.get('icon', None)
        if icon is not None:
            chore.icon = icon if icon else None
        # The add form treats a repeating chore with no days as every day.
        # An empty list used to force is_daily off, so editing the title or
        # points of that chore turned it into a one-off and the morning reset
        # never brought it back.
        if isinstance(days_of_week, str):
            days_of_week = [days_of_week]
        cleaned_days = []
        if isinstance(days_of_week, list):
            for day in days_of_week:
                text = str(day).strip().lower()
                if text:
                    cleaned_days.append(text)
        if cleaned_days:
            chore.days_of_week = ','.join(cleaned_days)
            chore.is_daily = True
        else:
            chore.days_of_week = None
            if 'is_daily' in data:
                chore.is_daily = _form_flag_is_true(data.get('is_daily'))
            else:
                chore.is_daily = False
        db.session.commit()
        log_activity('chore_edited', f"Chore '{title}' was edited for {assigned_to}", user_name=assigned_to)
        return jsonify({
            'success': True,
            'is_daily': bool(chore.is_daily),
            'days_of_week': chore.days_of_week or '',
            'points': chore.points,
        })
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error editing chore: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 400

@routes_bp.route('/settings/gotify/test', methods=['GET', 'POST'])
def send_gotify_test():
    gotify_url = AppSetting.get('gotify_url', '')
    gotify_token = AppSetting.get('gotify_token', '')
    from flask import request, jsonify, make_response, flash, redirect, url_for
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if not gotify_url or not gotify_token:
        msg = 'Gotify URL or token not set.'
        if is_ajax:
            return make_response(msg, 400)
        flash(msg, 'error')
        return redirect(url_for('routes.settings'))
    try:
        r = requests.post(
            f"{gotify_url.rstrip('/')}/message?token={gotify_token}",
            json={
                "title": "Chores App Test",
                "message": "This is a test notification from your Chores & Rewards app.",
                "priority": 5
            },
            timeout=5
        )
        if r.status_code == 200:
            msg = 'Test notification sent!'
            if is_ajax:
                return msg
            flash(msg, 'success')
        else:
            msg = f'Failed to send notification: {r.text}'
            if is_ajax:
                return make_response(msg, 500)
            flash(msg, 'error')
    except Exception as e:
        msg = f'Error sending notification: {e}'
        if is_ajax:
            return make_response(msg, 500)




# --- API: Check Auth ---
@routes_bp.route('/api/check_auth', methods=['GET'])
def api_check_auth():
    # Returns whether the user is authenticated in the Flask session
    return jsonify({'authenticated': session.get('authenticated', False)})

# --- API: Person Login ---
@routes_bp.route('/api/person_login', methods=['POST'])
def api_person_login():
    """Log in as a specific family member. Sets the session for the whole browser session."""
    rl_key = _rl_key()
    rl_ok, retry_after = _rl_check(rl_key)
    if not rl_ok:
        return jsonify({'success': False, 'error': f'Too many attempts. Try again in {retry_after}s.', 'retry_after': retry_after}), 429

    data = request.get_json()
    if not data or 'person_id' not in data:
        return jsonify({'success': False, 'error': 'Person ID required'}), 400
    person_id = data['person_id']
    pin = str(data.get('pin', '')).strip()[:256]

    person = Person.query.get(int(person_id))
    if not person:
        return jsonify({'success': False, 'error': 'Person not found'}), 404

    # A member with no PIN must not become a session. The master PIN is the
    # front door; this endpoint only accepts a stored PIN.
    if not acceptable_secret(pin) or not person.check_pin(pin):
        remaining = _rl_fail(rl_key)
        if remaining == 0:
            return jsonify({'success': False, 'error': f'Too many wrong attempts. Locked for {_PIN_LOCKOUT_SECONDS}s.', 'retry_after': _PIN_LOCKOUT_SECONDS}), 429
        word = 'attempt' if remaining == 1 else 'attempts'
        return jsonify({'success': False, 'error': f'Incorrect PIN — {remaining} {word} left'}), 401

    _rl_success(rl_key)
    start_family_session(
        adult=bool(person.is_admin),
        adult_name=person.name if person.is_admin else None,
        person_id=person.id,
        person_name=person.name,
    )

    return jsonify({
        'success': True,
        'person_name': person.name,
        'is_admin': bool(person.is_admin),
    })

# --- API: Auth Status (adult mode + session person) ---
@routes_bp.route('/api/auth_status', methods=['GET'])
def api_auth_status():
    return jsonify({
        'authenticated': session.get('authenticated', False),
        'adult_mode': session.get('adult_mode', False),
        'adult_name': session.get('adult_name', None),
        'person_name': session.get('person_name', None),
        'person_id': session.get('person_id', None),
    })

# --- API: Adult Login (per-person PIN) ---
@routes_bp.route('/api/adult_login', methods=['POST'])
def api_adult_login():
    rl_key = _rl_key()
    rl_ok, retry_after = _rl_check(rl_key)
    if not rl_ok:
        return jsonify({'success': False, 'error': f'Too many attempts. Try again in {retry_after}s.', 'retry_after': retry_after}), 429

    data = request.get_json()
    if not data or 'pin' not in data:
        return jsonify({'success': False, 'error': 'PIN is required'}), 400
    pin = str(data['pin']).strip()[:256]

    # Try each admin person's PIN first
    admins = Person.query.filter_by(is_admin=True).all()
    for person in admins:
        if acceptable_secret(pin) and person.check_pin(pin):
            _rl_success(rl_key)
            start_family_session(adult=True, adult_name=person.name, person_id=person.id, person_name=person.name)
            return jsonify({'success': True, 'adult_name': person.name})

    # Fallback: master PIN
    master_pin_hash = AppSetting.get('master_pin')
    if master_pin_hash and acceptable_secret(pin) and pin_matches(pin, master_pin_hash):
        _rl_success(rl_key)
        start_family_session(adult=True, adult_name='Admin')
        return jsonify({'success': True, 'adult_name': 'Admin'})

    remaining = _rl_fail(rl_key)
    if remaining == 0:
        return jsonify({'success': False, 'error': f'Too many wrong attempts. Locked for {_PIN_LOCKOUT_SECONDS}s.', 'retry_after': _PIN_LOCKOUT_SECONDS}), 429
    word = 'attempt' if remaining == 1 else 'attempts'
    return jsonify({'success': False, 'error': f'Incorrect PIN — {remaining} {word} left'}), 401

# --- API: Adult Logout (lock back to child mode; keeps the person session) ---
@routes_bp.route('/api/adult_logout', methods=['POST'])
def api_adult_logout():
    session.pop('adult_mode', None)
    session.pop('adult_name', None)
    # Keep 'authenticated', 'person_id', 'person_name' — the person stays logged in
    return jsonify({'success': True})

@routes_bp.route('/api/bonus_settings', methods=['GET'])
def api_bonus_settings():
    # AppSetting already imported at top
    bonus_mode = AppSetting.get('bonus_mode', 'static')
    bonus_static = AppSetting.get('bonus_static', '10')
    bonus_min = AppSetting.get('bonus_min', '2')
    bonus_max = AppSetting.get('bonus_max', '8')
    quiz_correct_minutes = ensure_quiz_correct_minutes()
    return jsonify({
        'bonus_mode': bonus_mode,
        'bonus_static': bonus_static,
        'bonus_min': bonus_min,
        'bonus_max': bonus_max,
        'quiz_correct_minutes': quiz_correct_minutes,
    })

@routes_bp.route('/api/person_points', methods=['GET'])
def api_person_points():
    name = request.args.get('name', '').strip()
    if not name:
        return jsonify({'success': False, 'error': 'name required'}), 400
    person = Person.query.filter_by(name=name).first()
    if not person:
        return jsonify({'success': False, 'error': 'Person not found'}), 404
    reward_mode = AppSetting.get_reward_system()
    if reward_mode == 'tech_time':
        minutes = tech_time_balance(person.id)
        return jsonify({
            'success': True,
            'points': minutes,
            'tech_minutes': minutes,
            'tech_time_display': format_tech_minutes(minutes),
            'reward_mode': reward_mode,
        })
    return jsonify({
        'success': True,
        'points': _round_points(person.points + person.bonus_points),
        'reward_mode': reward_mode,
    })


@routes_bp.route('/api/meal_planner', methods=['GET', 'POST'])
def api_meal_planner():
    try:
        if request.method in ('GET', 'HEAD'):
            week_start_str = request.args.get('week_start', '').strip()
            try:
                week_start = date.fromisoformat(week_start_str)
            except (ValueError, TypeError, AttributeError):
                week_start = _get_week_start()
            plan, suggestions, recurring = _get_meal_planner_data(week_start)
            return jsonify({
                'success': True,
                'week_start': week_start.isoformat(),
                'week_days': _build_meal_week_days(week_start),
                'plan': plan,
                'recurring': recurring,
                'suggestions': suggestions,
            })

        data = request.get_json() or {}
        week_start_str = data.get('week_start', '') if isinstance(data.get('week_start'), str) else ''
        try:
            week_start = _get_week_start(date.fromisoformat(week_start_str.strip()))
        except (ValueError, TypeError, AttributeError):
            week_start = _get_week_start()

        input_plan = data.get('plan', {})
        input_recurring = data.get('recurring', {})

        # Load full stored plan and merge only the target week's data into it
        stored_plan_str = AppSetting.get('meal_planner_plan_json', '{}')
        try:
            full_stored_plan = _json.loads(stored_plan_str)
        except Exception:
            full_stored_plan = {}
        if not isinstance(full_stored_plan, dict):
            full_stored_plan = {}
        week_data = _normalize_meal_plan(input_plan, week_start)
        normalized_recurring = _normalize_meal_recurring(input_recurring)
        for offset in range(7):
            full_stored_plan.pop((week_start + timedelta(days=offset)).isoformat(), None)
        full_stored_plan.update(_meal_overrides_to_store(week_data, normalized_recurring, week_start))
        full_stored_plan = _drop_blank_stored_meals(full_stored_plan)

        AppSetting.set('meal_planner_plan_json', _json.dumps(full_stored_plan))
        AppSetting.set('meal_planner_recurring_json', _json.dumps(normalized_recurring))
        log_activity('settings_updated', 'Meal planner was updated')
        plan_for_week = _merge_meal_plan_with_recurring(full_stored_plan, normalized_recurring, week_start)
        return jsonify({'success': True, 'plan': plan_for_week, 'recurring': normalized_recurring})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_planner_suggestions', methods=['POST'])
def api_meal_planner_suggestions():
    try:
        data = request.get_json() or {}
        raw_suggestions = data.get('suggestions', [])
        if not isinstance(raw_suggestions, list):
            return jsonify({'success': False, 'error': 'suggestions must be a list'}), 400

        cleaned = []
        seen = set()
        for item in raw_suggestions:
            text = str(item).strip()[:80]
            if text and text.lower() not in seen:
                cleaned.append(text)
                seen.add(text.lower())

        AppSetting.set('meal_planner_suggestions_json', _json.dumps(cleaned))
        log_activity('settings_updated', 'Meal planner suggestions were updated')
        return jsonify({'success': True, 'suggestions': cleaned})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_ingredients', methods=['GET', 'POST'])
def api_meal_ingredients():
    try:
        if request.method in ('GET', 'HEAD'):
            try:
                data = _json.loads(AppSetting.get('meal_ingredients_json', '{}'))
            except Exception:
                data = {}
            return jsonify({'success': True, 'ingredients': data if isinstance(data, dict) else {}})

        data = request.get_json() or {}
        raw = data.get('ingredients', {})
        if not isinstance(raw, dict):
            return jsonify({'success': False, 'error': 'ingredients must be an object'}), 400

        cleaned = {}
        for meal_name, items in raw.items():
            key = str(meal_name).strip().lower()[:80]
            if not key or not isinstance(items, list):
                continue
            clean_items = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                name = str(item.get('name', '')).strip()[:80]
                store = re.sub(r'[^a-z0-9\-]', '', str(item.get('store', 'aldi')).strip().lower())[:50]
                if not store:
                    store = 'aldi'
                qty = str(item.get('qty', '')).strip()[:40]
                if name:
                    clean_items.append({'name': name, 'store': store, 'qty': qty})
            if clean_items:
                cleaned[key] = clean_items

        AppSetting.set('meal_ingredients_json', _json.dumps(cleaned))
        log_activity('settings_updated', 'Meal ingredients updated')
        return jsonify({'success': True, 'ingredients': cleaned})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_image', methods=['POST'])
def api_meal_image():
    try:
        meal_key = request.form.get('meal_key', '').strip().lower()[:80]
        if not meal_key:
            return jsonify({'success': False, 'error': 'meal_key required'}), 400
        file = request.files.get('image')
        if not file or not file.filename:
            return jsonify({'success': False, 'error': 'No image provided'}), 400
        ext = safe_stored_extension(file.filename, {'.jpg', '.jpeg', '.png', '.gif', '.webp'})
        if not ext:
            return jsonify({'success': False, 'error': 'Invalid file type'}), 400
        unique_filename = f"meal_{uuid.uuid4().hex[:12]}{ext}"
        upload_folder = os.path.join(current_app.root_path, 'static', 'uploads', 'meals')
        os.makedirs(upload_folder, exist_ok=True)
        file.save(os.path.join(upload_folder, unique_filename))
        image_url = url_for('static', filename=f'uploads/meals/{unique_filename}')
        try:
            images = _json.loads(AppSetting.get('meal_images_json', '{}'))
        except Exception:
            images = {}
        if not isinstance(images, dict):
            images = {}
        images[meal_key] = image_url
        AppSetting.set('meal_images_json', _json.dumps(images))
        return jsonify({'success': True, 'image_url': image_url})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_image_url', methods=['POST'])
def api_meal_image_url():
    try:
        data = request.get_json() or {}
        meal_key = str(data.get('meal_key', '')).strip().lower()[:80]
        url = str(data.get('url', '')).strip()[:2048]
        if not meal_key:
            return jsonify({'success': False, 'error': 'meal_key required'}), 400
        if not url or not url.startswith(('http://', 'https://')):
            return jsonify({'success': False, 'error': 'Invalid URL: must start with http:// or https://'}), 400
        try:
            images = _json.loads(AppSetting.get('meal_images_json', '{}'))
        except Exception:
            images = {}
        if not isinstance(images, dict):
            images = {}
        images[meal_key] = url
        AppSetting.set('meal_images_json', _json.dumps(images))
        return jsonify({'success': True, 'image_url': url})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_image/delete', methods=['POST'])
def api_meal_image_delete():
    try:
        data = request.get_json() or {}
        meal_key = str(data.get('meal_key', '')).strip().lower()[:80]
        if not meal_key:
            return jsonify({'success': False, 'error': 'meal_key required'}), 400
        try:
            images = _json.loads(AppSetting.get('meal_images_json', '{}'))
        except Exception:
            images = {}
        if not isinstance(images, dict):
            images = {}
        images.pop(meal_key, None)
        AppSetting.set('meal_images_json', _json.dumps(images))
        return jsonify({'success': True})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_social', methods=['GET'])
def api_meal_social():
    try:
        return jsonify({'success': True, 'social': _get_meal_social()})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_comment', methods=['POST'])
def api_meal_comment():
    try:
        data = request.get_json() or {}
        meal_key = str(data.get('meal_key', '')).strip().lower()[:80]
        text = str(data.get('text', '')).strip()[:500]
        author = _canonical_family_name(data.get('author'))
        if not meal_key:
            return jsonify({'success': False, 'error': 'meal_key required'}), 400
        if not text:
            return jsonify({'success': False, 'error': 'Comment cannot be empty'}), 400
        if not author:
            return jsonify({'success': False, 'error': 'Pick who is commenting'}), 400

        store = _get_meal_social()
        key, entry = _meal_social_entry(store, meal_key)
        if len(entry['comments']) >= 80:
            return jsonify({'success': False, 'error': 'Too many comments on this meal'}), 400

        comment = {
            'id': uuid.uuid4().hex[:16],
            'author': author,
            'text': text,
            'created_at': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
        }
        entry['comments'].append(comment)
        _save_meal_social(store)
        log_activity('settings_updated', f'Comment added on meal "{key}"', user_name=author)
        return jsonify({'success': True, 'comment': comment, 'social': store.get(key)})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_comment/delete', methods=['POST'])
def api_meal_comment_delete():
    try:
        data = request.get_json() or {}
        meal_key = str(data.get('meal_key', '')).strip().lower()[:80]
        comment_id = re.sub(r'[^a-z0-9]', '', str(data.get('comment_id', '')).strip().lower())[:24]
        if not meal_key or not comment_id:
            return jsonify({'success': False, 'error': 'meal_key and comment_id required'}), 400

        store = _get_meal_social()
        key, entry = _meal_social_entry(store, meal_key)
        before = len(entry['comments'])
        entry['comments'] = [c for c in entry['comments'] if c.get('id') != comment_id]
        if len(entry['comments']) == before:
            return jsonify({'success': False, 'error': 'Comment not found'}), 404
        if not entry['comments'] and not entry['votes']:
            store.pop(key, None)
        _save_meal_social(store)
        return jsonify({'success': True, 'social': store.get(key, {'comments': [], 'votes': {}})})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_vote', methods=['POST'])
def api_meal_vote():
    try:
        data = request.get_json() or {}
        meal_key = str(data.get('meal_key', '')).strip().lower()[:80]
        author = _canonical_family_name(data.get('author'))
        vote = str(data.get('vote', '')).strip().lower()
        if not meal_key:
            return jsonify({'success': False, 'error': 'meal_key required'}), 400
        if not author:
            return jsonify({'success': False, 'error': 'Pick who is voting'}), 400
        if vote not in ('like', 'dislike', ''):
            return jsonify({'success': False, 'error': 'vote must be like, dislike, or empty'}), 400

        store = _get_meal_social()
        key, entry = _meal_social_entry(store, meal_key)
        current = entry['votes'].get(author)
        if not vote or current == vote:
            entry['votes'].pop(author, None)
        else:
            entry['votes'][author] = vote
        if not entry['comments'] and not entry['votes']:
            store.pop(key, None)
        _save_meal_social(store)
        return jsonify({'success': True, 'social': store.get(key, {'comments': [], 'votes': {}})})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/meal_social/delete', methods=['POST'])
def api_meal_social_delete():
    try:
        data = request.get_json() or {}
        meal_key = str(data.get('meal_key', '')).strip().lower()[:80]
        if not meal_key:
            return jsonify({'success': False, 'error': 'meal_key required'}), 400
        store = _get_meal_social()
        store.pop(meal_key, None)
        _save_meal_social(store)
        return jsonify({'success': True})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/shopping_list', methods=['GET', 'POST'])
def api_shopping_list():
    try:
        if request.method in ('GET', 'HEAD'):
            try:
                data = _json.loads(AppSetting.get('shopping_list_json', '{}'))
            except Exception:
                data = {}
            if not isinstance(data, dict):
                data = {}
            return jsonify({'success': True,
                            'checked': data.get('checked', {}),
                            'general': data.get('general', []),
                            'hidden': data.get('hidden', {}),
                            'active': data.get('active', []),
                            'meal_order': data.get('meal_order', []),
                            'archived': data.get('archived', [])})

        data = request.get_json() or {}
        checked = data.get('checked', {})
        general = data.get('general', [])
        hidden = data.get('hidden', {})
        active = data.get('active', [])
        meal_order = data.get('meal_order', [])
        if not isinstance(checked, dict):
            checked = {}
        if not isinstance(general, list):
            general = []
        if not isinstance(hidden, dict):
            hidden = {}
        if not isinstance(active, list):
            active = []
        if not isinstance(meal_order, list):
            meal_order = []

        clean_checked = {str(k).strip()[:200]: bool(v) for k, v in checked.items() if str(k).strip()}
        seen = set()
        clean_general = []
        for item in general:
            if not isinstance(item, dict):
                continue
            name = str(item.get('name', '')).strip()[:80]
            store = re.sub(r'[^a-z0-9\-]', '', str(item.get('store', 'aldi')).strip().lower())[:50]
            if not store:
                store = 'aldi'
            # The same name can be on two store lists. Milk at Aldi and milk
            # at Woolworths are different lines. A repeat at one store is not.
            identity = (name.lower(), store)
            if name and identity not in seen:
                clean_general.append({'name': name, 'store': store})
                seen.add(identity)

        clean_hidden = {}
        for store_id, meal_keys in hidden.items():
            sid = re.sub(r'[^a-z0-9\-]', '', str(store_id).strip().lower())[:50]
            if sid and isinstance(meal_keys, list):
                clean_hidden[sid] = [str(k).strip()[:80] for k in meal_keys if str(k).strip()]

        seen_active = set()
        clean_active = []
        for k in active:
            key = str(k).strip()[:80]
            if key and key not in seen_active:
                clean_active.append(key)
                seen_active.add(key)

        seen_order = set()
        clean_meal_order = []
        for k in meal_order:
            key = str(k).strip()[:80]
            if key and key not in seen_order:
                clean_meal_order.append(key)
                seen_order.add(key)

        archived = data.get('archived', [])
        if not isinstance(archived, list):
            archived = []
        seen_arch = set()
        clean_archived = []
        for item in archived:
            if not isinstance(item, dict):
                continue
            name = str(item.get('name', '')).strip()[:80]
            store = re.sub(r'[^a-z0-9\-]', '', str(item.get('store', '')).strip().lower())[:50]
            identity = (name.lower(), store)
            if name and identity not in seen_arch:
                clean_archived.append({'name': name, 'store': store})
                seen_arch.add(identity)

        payload = {'checked': clean_checked, 'general': clean_general, 'hidden': clean_hidden, 'active': clean_active, 'meal_order': clean_meal_order, 'archived': clean_archived}
        AppSetting.set('shopping_list_json', _json.dumps(payload))
        return jsonify({'success': True, 'checked': clean_checked, 'general': clean_general, 'hidden': clean_hidden, 'active': clean_active, 'meal_order': clean_meal_order, 'archived': clean_archived})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/notes', methods=['GET', 'POST'])
def api_notes():
    try:
        if request.method in ('GET', 'HEAD'):
            try:
                data = _json.loads(AppSetting.get('notes_kanban_json', '{}'))
            except Exception:
                data = {}
            if not isinstance(data, dict):
                data = {}
            columns = data.get('columns', [])
            notes = data.get('notes', [])
            if not columns:
                columns = [
                    {'id': 'col-todo', 'title': 'To Do', 'color': '#fef08a'},
                    {'id': 'col-house', 'title': 'House', 'color': '#86efac'},
                    {'id': 'col-reminders', 'title': 'Reminders', 'color': '#93c5fd'},
                ]
            return jsonify({'success': True, 'columns': columns, 'notes': notes})

        data = request.get_json() or {}
        columns = data.get('columns', [])
        notes = data.get('notes', [])

        if not isinstance(columns, list):
            columns = []
        if not isinstance(notes, list):
            notes = []

        clean_cols = []
        seen_col_ids = set()
        for col in columns:
            if not isinstance(col, dict):
                continue
            col_id = re.sub(r'[^a-z0-9\-]', '', str(col.get('id', '')).strip().lower())[:60]
            title = str(col.get('title', '')).strip()[:80]
            color = str(col.get('color', '#fef08a')).strip()[:20]
            if not col_id or not title or col_id in seen_col_ids:
                continue
            if not re.match(r'^#[0-9a-fA-F]{3,8}$', color):
                color = '#fef08a'
            clean_cols.append({'id': col_id, 'title': title, 'color': color})
            seen_col_ids.add(col_id)

        clean_notes = []
        seen_note_ids = set()
        for note in notes:
            if not isinstance(note, dict):
                continue
            note_id = re.sub(r'[^a-z0-9\-]', '', str(note.get('id', '')).strip().lower())[:60]
            column_id = re.sub(r'[^a-z0-9\-]', '', str(note.get('column_id', '')).strip().lower())[:60]
            text = str(note.get('text', '')).strip()[:500]
            checked = bool(note.get('checked', False))
            order = int(note.get('order', 0)) if isinstance(note.get('order'), (int, float)) else 0
            deleted = bool(note.get('deleted', False))
            deleted_at = str(note.get('deleted_at', '')).strip()[:40]
            if not note_id or not text or note_id in seen_note_ids:
                continue
            clean_notes.append({
                'id': note_id,
                'column_id': column_id,
                'text': text,
                'checked': checked,
                'order': order,
                'deleted': deleted,
                'deleted_at': deleted_at,
            })
            seen_note_ids.add(note_id)

        payload = {'columns': clean_cols, 'notes': clean_notes}
        AppSetting.set('notes_kanban_json', _json.dumps(payload))
        return jsonify({'success': True, 'columns': clean_cols, 'notes': clean_notes})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/text_pads', methods=['GET', 'POST'])
def api_text_pads():
    try:
        if request.method in ('GET', 'HEAD'):
            try:
                pads = _json.loads(AppSetting.get('text_pads_json', '[]'))
            except Exception:
                pads = []
            if not isinstance(pads, list):
                pads = []
            return jsonify({'success': True, 'pads': pads})

        data = request.get_json() or {}
        pads = data.get('pads', [])
        if not isinstance(pads, list):
            pads = []

        clean_pads = []
        seen_ids = set()
        for pad in pads:
            if not isinstance(pad, dict):
                continue
            pad_id = str(pad.get('id', '')).strip()[:80]
            if not pad_id or pad_id in seen_ids:
                continue
            title = str(pad.get('title', '')).strip()[:80]
            content = str(pad.get('content', '')).strip()[:100000]
            created_at = str(pad.get('created_at', '')).strip()[:30]
            clean_pads.append({'id': pad_id, 'title': title, 'content': content, 'created_at': created_at})
            seen_ids.add(pad_id)

        AppSetting.set('text_pads_json', _json.dumps(clean_pads))
        return jsonify({'success': True, 'pads': clean_pads})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


DASHBOARD_NOTE_COLORS = ('#fef08a', '#fecaca', '#bbf7d0', '#bfdbfe', '#e9d5ff', '#fed7aa')


@routes_bp.route('/api/dashboard_notes', methods=['GET', 'POST'])
def api_dashboard_notes():
    """Small post-it style notes shown on the dashboard landing section."""
    try:
        if request.method in ('GET', 'HEAD'):
            try:
                notes = _json.loads(AppSetting.get('dashboard_notes_json', '[]'))
            except Exception:
                notes = []
            if not isinstance(notes, list):
                notes = []
            return jsonify({'success': True, 'notes': notes})

        data = request.get_json() or {}
        notes = data.get('notes', [])
        if not isinstance(notes, list):
            notes = []

        def _clamp_note_dim(value, lo, hi):
            try:
                n = int(value)
            except (TypeError, ValueError):
                return None
            return max(lo, min(hi, n))

        clean_notes = []
        seen_ids = set()
        for note in notes:
            if not isinstance(note, dict):
                continue
            note_id = str(note.get('id', '')).strip()[:80]
            if not note_id or note_id in seen_ids:
                continue
            text = str(note.get('text', '')).strip()[:500]
            color = str(note.get('color', '')).strip()
            if color not in DASHBOARD_NOTE_COLORS:
                color = DASHBOARD_NOTE_COLORS[0]
            cleaned = {'id': note_id, 'text': text, 'color': color}
            width = _clamp_note_dim(note.get('width'), 160, 640)
            height = _clamp_note_dim(note.get('height'), 140, 560)
            if width is not None:
                cleaned['width'] = width
            if height is not None:
                cleaned['height'] = height
            
            text_size = str(note.get('text_size', 'md')).strip().lower()
            if text_size not in ('sm', 'md', 'lg'):
                text_size = 'md'
            cleaned['text_size'] = text_size

            clean_notes.append(cleaned)
            seen_ids.add(note_id)

        AppSetting.set('dashboard_notes_json', _json.dumps(clean_notes))
        return jsonify({'success': True, 'notes': clean_notes})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/shopping_stores', methods=['GET', 'POST'])
def api_shopping_stores():
    try:
        if request.method in ('GET', 'HEAD'):
            return jsonify({'success': True, 'stores': _get_shopping_stores()})

        data = request.get_json() or {}
        raw = data.get('stores', [])
        if not isinstance(raw, list):
            return jsonify({'success': False, 'error': 'stores must be an array'}), 400

        cleaned = []
        seen_ids = set()
        for s in raw:
            if not isinstance(s, dict):
                continue
            store_id = re.sub(r'[^a-z0-9\-]', '', str(s.get('id', '')).strip().lower())[:50]
            name = str(s.get('name', '')).strip()[:80]
            icon = _clean_store_icon(s.get('icon'), store_id)
            if not store_id or not name or store_id in seen_ids:
                continue
            cleaned.append({'id': store_id, 'name': name, 'icon': icon})
            seen_ids.add(store_id)

        if not cleaned:
            return jsonify({'success': False, 'error': 'at least one valid store required'}), 400

        AppSetting.set('shopping_stores_json', _json.dumps(cleaned))
        log_activity('settings_updated', 'Shopping stores updated')
        return jsonify({'success': True, 'stores': cleaned})
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


import bcrypt
from flask import session

# Remove the old get_master_pin endpoint
# @routes_bp.route('/api/get_master_pin', methods=['GET'])
# def api_get_master_pin():
#     from models import AppSetting
#     master_pin = AppSetting.get('master_pin')
#     if master_pin is None:
#         return jsonify({'success': False, 'error': 'Master PIN not set'}), 404
#     return jsonify({'success': True, 'master_pin': master_pin})

# Configure upload folder and allowed extensions
UPLOAD_FOLDER = 'static/uploads'
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif'}

def allowed_file(filename):
    return safe_stored_extension(filename, ALLOWED_EXTENSIONS) is not None

def get_person_by_name(name):
    """
    Retrieve a person object from the database by name.
    """
    return Person.query.filter_by(name=name).first()


def _daily_due_datetime_for_today(due_datetime, today):
    """Move a repeating chore's due time onto ``today``, keeping the clock time.

    ``due_date`` is only the day the chore next appears. The points deadline is
    ``due_datetime``. Leaving that timestamp on the day the chore was created
    makes every later completion overdue, so a daily chore with a due time
    stops paying out after the first deadline.
    """
    if due_datetime is None:
        return None
    if due_datetime.date() >= today:
        return due_datetime
    return due_datetime.replace(year=today.year, month=today.month, day=today.day)


def reset_daily_chores():
    """
    For each daily chore, if its due_date is before today then:
      - Mark it as not completed (so it reappears), and
      - Update its due_date to today.
    A due time moves forward with that day, keeping the same clock time.
    It stays put while the chore is still completed. Undo decides whether
    points were awarded by comparing the completion to due_datetime, so
    moving that deadline onto a later time makes an unpaid overdue
    completion look on time and takes points away.
    This ensures daily chores reoccur each day until deleted, and allows skipping a day.
    IMPORTANT: Only resets chores that are daily AND NOT marked as deleted.
    """
    today = _family_today()
    print(f"[reset_daily_chores] Running daily chore reset for {today}")

    # Only select chores that are:
    # 1. Daily chores (is_daily=True)
    # 2. NOT marked as deleted (deleted=False)
    daily_chores = Chore.query.filter_by(is_daily=True, deleted=False).all()

    # Debug print each daily chore
    for chore in daily_chores:
        print(f"[reset_daily_chores] Found daily chore: ID={chore.id}, Title='{chore.title}', deleted={chore.deleted}, due_date={chore.due_date}")

    updated = False
    reset_count = 0


    # --- Gotify notification for overdue chores ---
    from models import AppSetting
    gotify_notify_due_chores_expired = AppSetting.get('gotify_notify_due_chores_expired', 'false') == 'true'
    gotify_url = AppSetting.get('gotify_url', '')
    gotify_token = AppSetting.get('gotify_token', '')
    gotify_notify_people = AppSetting.get('gotify_notify_people', '')
    gotify_notify_people = gotify_notify_people.split(',') if gotify_notify_people else []
    overdue_chores = []

    for chore in daily_chores:
        # Ensure the due_date is a date object (not datetime)
        chore_date = chore.due_date.date() if isinstance(chore.due_date, datetime) else chore.due_date
        was_incomplete = not chore.completed

        if chore_date is None or chore_date < today:
            print(f"[reset_daily_chores] Resetting chore: ID={chore.id}, Title='{chore.title}'")
            chore.completed = False
            chore.due_date = today
            updated = True
            reset_count += 1

        # Roll the due time only once this occurrence is open. A chore that is
        # still completed keeps the deadline it was finished against.
        if not chore.completed:
            rolled_due = _daily_due_datetime_for_today(chore.due_datetime, today)
            if rolled_due is not None and rolled_due != chore.due_datetime:
                chore.due_datetime = rolled_due
                updated = True

        # Only flag as overdue if the user explicitly set a due_datetime and it has passed.
        # Do NOT use chore.due_date here — that field is auto-managed by the daily reset
        # cycle (set to today each run) and has no meaning as a user deadline.
        # The due time has already been moved onto today, so this is today's deadline.
        # Chores brought back from a previous day were already finished then; don't
        # notify about them just because today's clock time is already past.
        if was_incomplete and chore.due_datetime is not None:
            if chore.due_datetime < datetime.utcnow():
                overdue_chores.append(chore)

    # Send Gotify notification for overdue chores if enabled
    if gotify_notify_due_chores_expired and gotify_url and gotify_token and overdue_chores:
        try:
            for chore in overdue_chores:
                assigned_to = chore.assigned_to or 'Unassigned'
                if gotify_notify_people and assigned_to not in gotify_notify_people:
                    continue
                msg = f"Chore '{chore.title}' assigned to {assigned_to} was not completed before its due date ({chore.due_date})."
                requests.post(
                    f"{gotify_url.rstrip('/')}/message?token={gotify_token}",
                    json={
                        "title": "Chore Overdue",
                        "message": msg,
                        "priority": 5
                    },
                    timeout=5
                )
        except Exception as e:
            print(f"[Gotify] Error sending overdue chore notification: {e}")

    # --- Gotify notification for overdue rewards ---
    gotify_notify_due_rewards_expired = AppSetting.get('gotify_notify_due_chores_expired', 'false') == 'true'
    gotify_url = AppSetting.get('gotify_url', '')
    gotify_token = AppSetting.get('gotify_token', '')
    if gotify_notify_due_rewards_expired and gotify_url and gotify_token:
        overdue_rewards = Reward.query.filter(Reward.completed == False, Reward.points_required > 0, Reward.assigned_to != None).all()
        for reward in overdue_rewards:
            # You may want to add your own overdue logic for rewards
            # For now, just notify if not completed
            try:
                msg = f"Reward '{reward.title}' assigned to {reward.assigned_to} is past its due date."
                requests.post(
                    f"{gotify_url.rstrip('/')}/message?token={gotify_token}",
                    json={
                        # Reward Overdue notification removed (no due date concept)
                    },
                    timeout=5
                )
            except Exception as e:
                print(f"[Gotify] Error sending overdue reward notification: {e}")

    if updated:
        db.session.commit()
        print(f"[reset_daily_chores] Reset {reset_count} daily chores")
        if reset_count > 0:
            log_activity('daily_chores_reset', f"{reset_count} daily chores were reset for today")
    else:
        print("[reset_daily_chores] No chores needed to be reset")

@routes_bp.route('/manifest.json')
def manifest():
    return current_app.send_static_file('manifest.json')

@routes_bp.route('/sw.js')
def service_worker():
    response = current_app.send_static_file('sw.js')
    response.headers['Content-Type'] = 'application/javascript'
    response.headers['Service-Worker-Allowed'] = '/'
    return response

@routes_bp.route('/')
def index():
    # AppSetting already imported at top
    master_pin = AppSetting.get('master_pin')
    # First-run setup wizard: if no people exist, redirect to setup
    if Person.query.count() == 0:
        return redirect(url_for('routes.setup_wizard'))
    # Only run the expensive reset (with Gotify HTTP calls) once per day
    family_today = _family_today()
    _today_str = str(family_today)
    if AppSetting.get('last_daily_reset', '') != _today_str:
        reset_daily_chores()
        AppSetting.set('last_daily_reset', _today_str)
    chores = Chore.query.filter(
        Chore.deleted == False,
        ((Chore.is_daily == False) | (Chore.due_date <= family_today))
    ).order_by(Chore.due_date).all()
    overdue_chore_ids = _timed_overdue_chore_ids(chores)
    rewards = Reward.query.all()
    family = Person.query.all()

    from sqlalchemy import func as _func
    _week_start = family_today - timedelta(days=family_today.weekday())
    _weekly = db.session.query(
        Chore.assigned_to,
        _func.count(Chore.id)
    ).filter(Chore.date_completed >= _week_start).group_by(Chore.assigned_to).all()
    _weekly_map = {row[0]: row[1] for row in _weekly}
    family_progress = {
        person.name: {'completed': _weekly_map.get(person.name, 0), 'total': _weekly_map.get(person.name, 0)}
        for person in family
    }

    # --- Celebration: pop the session flag and pass to template ---
    celebrate_person = session.pop('celebrate_person', None)
    celebrate_avatar = session.pop('celebrate_avatar', None)

    reward_system = AppSetting.get_reward_system()

    meal_planner_week_start = _get_week_start()
    meal_planner_week_days = _build_meal_week_days(meal_planner_week_start)
    meal_planner_plan, meal_planner_suggestions, meal_planner_recurring = _get_meal_planner_data(meal_planner_week_start)
    meal_ingredients, shopping_list_checked, shopping_list_general, shopping_hidden, shopping_active, shopping_stores, meal_images, shopping_meal_order, shopping_list_archived = _get_shopping_data()
    meal_social = _get_meal_social()
    family_members = [{
        'id': person.id,
        'name': person.name,
        'color': person.color or '#ffffff',
        'avatar_url': url_for('static', filename=('uploads/' + person.avatar) if person.avatar else 'default_avatar.png'),
    } for person in family]

    try:
        _notes_raw = _json.loads(AppSetting.get('notes_kanban_json', '{}'))
    except Exception:
        _notes_raw = {}
    if not isinstance(_notes_raw, dict):
        _notes_raw = {}
    notes_columns = _notes_raw.get('columns', [
        {'id': 'col-todo', 'title': 'To Do', 'color': '#fef08a'},
        {'id': 'col-house', 'title': 'House', 'color': '#86efac'},
        {'id': 'col-reminders', 'title': 'Reminders', 'color': '#93c5fd'},
    ])
    notes_notes = _notes_raw.get('notes', [])

    timezone = AppSetting.get('timezone', 'UTC')
    google_calendar_feature_enabled = is_google_calendar_feature_enabled()
    google_calendar_enabled = AppSetting.get('google_calendar_enabled', 'false') == 'true'
    google_calendar_events = []
    google_calendar_error = None
    google_calendar_week_columns = []
    if google_calendar_feature_enabled and google_calendar_enabled:
        google_calendar_events, google_calendar_error = fetch_google_calendar_events(timezone)
        try:
            tzinfo = ZoneInfo(timezone)
            local_today = datetime.now(tzinfo).date()
        except Exception:
            local_today = date.today()

        week_dates = [local_today + timedelta(days=offset) for offset in range(7)]
        events_by_day = {day.isoformat(): [] for day in week_dates}

        for event in google_calendar_events:
            event_day = event.get('start_date_iso')
            if event_day in events_by_day:
                events_by_day[event_day].append(event)

        for day in week_dates:
            day_iso = day.isoformat()
            day_events_all = sorted(
                events_by_day[day_iso],
                key=lambda item: (0 if item.get('all_day') else 1, item.get('start_time_sort', '23:59'))
            )
            day_events = _layout_day_events([e for e in day_events_all if not e.get('all_day')])
            all_day_events = [e for e in day_events_all if e.get('all_day')]
            google_calendar_week_columns.append({
                'day_name': day.strftime('%a'),
                'day_full': day.strftime('%A'),
                'date_label': day.strftime('%d %b'),
                'date_iso': day_iso,
                'is_today': day == local_today,
                'events': day_events,
                'all_day_events': all_day_events,
            })

    gcal_hour_labels = [datetime(2000, 1, 1, hour).strftime('%I %p').lstrip('0') for hour in range(24)]

    quiz_questions_enabled = AppSetting.get('quiz_questions_enabled', 'true').lower() == 'true'
    quiz_questions = load_quiz_questions()
    
    # Load person ages for frontend use
    person_ages = load_person_ages()
    
    # Pass all quiz questions to frontend - filtering will be done client-side based on person
    filtered_questions = quiz_questions

    # --- Streak data per person ---
    person_streaks = {s.person_id: s for s in PersonStreak.query.all()}

    # --- Badge data per person (list of dicts) ---
    person_badges = {}
    for b in PersonBadge.query.order_by(PersonBadge.earned_at).all():
        bd = BADGE_DEFINITIONS.get(b.badge_key)
        if bd:
            person_badges.setdefault(b.person_id, []).append({
                'key': b.badge_key,
                'emoji': bd['emoji'],
                'name': bd['name'],
                'desc': bd['desc'],
            })

    # --- Data for profile badge modals ---
    badge_definitions_list = [{'key': k, **v} for k, v in BADGE_DEFINITIONS.items()]
    person_earned_keys = {str(pid): [b['key'] for b in badges] for pid, badges in person_badges.items()}
    _totals = db.session.query(
        Chore.assigned_to_id,
        _func.count(Chore.id)
    ).filter(Chore.completed == True, Chore.assigned_to_id.isnot(None)).group_by(Chore.assigned_to_id).all()
    person_total_completed = {str(pid): cnt for pid, cnt in _totals}

    from flask import make_response
    resp = make_response(render_template(
        'index.html',
        chores=chores,
        rewards=rewards,
        family=family,
        family_progress=family_progress,
        get_person_by_name=get_person_by_name,
        celebrate_person=celebrate_person,
        celebrate_avatar=celebrate_avatar,
        master_pin_set=bool(master_pin),
        reward_system=reward_system,
        tech_minutes_by_person=tech_time_balances([person.id for person in family]),
        meal_planner_week_start=meal_planner_week_start.isoformat(),
        meal_planner_week_days=meal_planner_week_days,
        meal_planner_plan=meal_planner_plan,
        meal_planner_recurring=meal_planner_recurring,
        meal_planner_suggestions=meal_planner_suggestions,
        meal_ingredients=meal_ingredients,
        shopping_list_checked=shopping_list_checked,
        shopping_list_general=shopping_list_general,
        shopping_hidden=shopping_hidden,
        shopping_active=shopping_active,
        shopping_stores=shopping_stores,
        meal_images=meal_images,
        shopping_meal_order=shopping_meal_order,
        shopping_list_archived=shopping_list_archived,
        meal_social=meal_social,
        family_members=family_members,
        notes_columns=notes_columns,
        notes_notes=notes_notes,
        timedelta=timedelta,
        current_date=family_today,
        timezone=timezone,
        google_calendar_feature_enabled=google_calendar_feature_enabled,
        google_calendar_enabled=google_calendar_enabled,
        google_calendar_events=google_calendar_events,
        google_calendar_week_columns=google_calendar_week_columns,
        gcal_hour_labels=gcal_hour_labels,
        google_calendar_error=google_calendar_error,
        quiz_questions=filtered_questions,
        quiz_questions_enabled=quiz_questions_enabled,
        person_ages=person_ages,
        person_streaks=person_streaks,
        person_badges=person_badges,
        badge_definitions_list=badge_definitions_list,
        person_earned_keys=person_earned_keys,
        person_total_completed=person_total_completed,
        extra_chores=_get_extra_chores(),
        overdue_chore_ids=overdue_chore_ids,
    ))
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp
    # ...existing code...


@routes_bp.route('/setup', methods=['GET', 'POST'])
def setup_wizard():
    import bcrypt
    # Wizard is only shown on first run: if ANY admin person with a PIN exists, skip it
    has_admin_with_pin = Person.query.filter_by(is_admin=True).filter(Person.pin.isnot(None)).first()
    if has_admin_with_pin:
        return redirect(url_for('routes.index'))

    if request.method == 'POST':
        people_names   = request.form.getlist('people[]')
        person_colors  = request.form.getlist('person_color[]')
        person_ages    = request.form.getlist('person_age[]')
        person_is_admin = request.form.getlist('person_is_admin[]')   # values: person index (0-based) of admin entries
        person_pins    = request.form.getlist('person_pin[]')
        reward_system  = request.form.get('reward_system', 'points')
        bonus_mode     = request.form.get('bonus_mode', 'static')
        bonus_static   = request.form.get('bonus_static', '')
        bonus_min      = request.form.get('bonus_min', '')
        bonus_max      = request.form.get('bonus_max', '')
        bonus_once_per_day = 'bonus_once_per_day' in request.form
        timezone       = request.form.get('timezone', 'UTC')
        avatar_files   = request.files.getlist('person_avatar[]')

        # Validate: at least one person, and at least one adult with a PIN
        errors = []
        if not any(n.strip() for n in people_names):
            errors.append('Add at least one family member.')

        # Build admin index set from submitted checkboxes
        admin_indices = set()
        for val in person_is_admin:
            try:
                admin_indices.add(int(val))
            except (ValueError, TypeError):
                pass

        # Check each admin has a non-empty valid PIN
        at_least_one_admin_pin = False
        for idx in admin_indices:
            pin = person_pins[idx].strip() if idx < len(person_pins) else ''
            if acceptable_secret(pin):
                at_least_one_admin_pin = True
            else:
                name = people_names[idx].strip() if idx < len(people_names) else f'Person {idx+1}'
                errors.append(f'{name} is marked as an adult but needs a PIN of 4 to 64 characters.')

        if not errors and not at_least_one_admin_pin:
            errors.append('At least one adult account with a PIN of 4 to 64 characters is required.')

        if errors:
            people = Person.query.all()
            return render_template('setup_wizard.html',
                                   people=people,
                                   wizard_errors=errors,
                                   form_data=request.form)

        # Save people
        new_persons = []
        for idx, name in enumerate(people_names):
            name = name.strip()
            if not name:
                continue
            color = person_colors[idx] if idx < len(person_colors) else '#cccccc'
            avatar_filename = 'default_avatar.png'
            if avatar_files and idx < len(avatar_files):
                file = avatar_files[idx]
                if file and file.filename and allowed_file(file.filename):
                    ext = os.path.splitext(secure_filename(file.filename))[1]
                    unique_filename = f"setup_{uuid.uuid4().hex}{ext}"
                    upload_folder = os.path.join(current_app.root_path, current_app.config.get('UPLOAD_FOLDER', UPLOAD_FOLDER))
                    os.makedirs(upload_folder, exist_ok=True)
                    file.save(os.path.join(upload_folder, unique_filename))
                    avatar_filename = unique_filename

            is_admin = idx in admin_indices
            person = Person(name=name, color=color, avatar=avatar_filename, is_admin=is_admin)
            if is_admin:
                pin = person_pins[idx].strip() if idx < len(person_pins) else ''
                person.set_pin(pin)
            db.session.add(person)
            new_persons.append((idx, person))

        db.session.flush()  # get IDs before commit

        # Save ages keyed by person ID
        person_ages_dict = load_person_ages()
        for idx, person in new_persons:
            age_val = person_ages[idx].strip() if idx < len(person_ages) else ''
            if age_val:
                try:
                    person_ages_dict[str(person.id)] = int(age_val)
                except ValueError:
                    pass
        save_person_ages(person_ages_dict)

        # Save the first admin's PIN as the master PIN (used for initial app login)
        for idx, person in new_persons:
            if person.is_admin and person.pin:
                AppSetting.set('master_pin', person.pin)
                break

        if reward_system not in ('points', 'cash', 'tech_time'):
            reward_system = 'points'
        AppSetting.set_reward_system(reward_system)
        if reward_system == 'tech_time':
            raise_extra_chore_screen_time()
        AppSetting.set('bonus_mode', bonus_mode)
        AppSetting.set('bonus_static', bonus_static)
        AppSetting.set('bonus_min', bonus_min)
        AppSetting.set('bonus_max', bonus_max)
        AppSetting.set('bonus_once_per_day', str(bonus_once_per_day))
        AppSetting.set('timezone', timezone)
        db.session.commit()

        person_names_list = [n.strip() for n in people_names if n.strip()]
        log_activity(
            'setup_completed',
            f"Setup wizard completed. Added family members: {', '.join(person_names_list)}. Reward system: {reward_system}.",
            user_name='System'
        )
        return redirect(url_for('routes.index'))

    # GET
    people = Person.query.all()
    return render_template(
        'setup_wizard.html',
        people=people,
        wizard_errors=[],
        form_data={},
        default_timezone=os.getenv('TZ', 'UTC'),
    )

@routes_bp.route('/api/login', methods=['POST'])
def api_login():
    # New login endpoint to verify pin and create session
    # AppSetting already imported at top
    rl_key = _rl_key()
    rl_ok, retry_after = _rl_check(rl_key)
    if not rl_ok:
        return jsonify({'success': False, 'error': f'Too many attempts. Try again in {retry_after}s.', 'retry_after': retry_after}), 429

    data = request.get_json()
    if not data or 'pin' not in data:
        return jsonify({'success': False, 'error': 'PIN is required'}), 400
    pin = str(data['pin']).strip()[:256]
    master_pin_hash = AppSetting.get('master_pin')
    if not master_pin_hash:
        pin_matches(pin, None)
        return jsonify({'success': False, 'error': 'Master PIN not set'}), 500
    if acceptable_secret(pin) and pin_matches(pin, master_pin_hash):
        _rl_success(rl_key)
        start_family_session(adult=True, adult_name='Admin')
        return jsonify({'success': True, 'adult_name': 'Admin'})
    else:
        remaining = _rl_fail(rl_key)
        if remaining == 0:
            return jsonify({'success': False, 'error': f'Too many wrong attempts. Locked for {_PIN_LOCKOUT_SECONDS}s.', 'retry_after': _PIN_LOCKOUT_SECONDS}), 429
        word = 'attempt' if remaining == 1 else 'attempts'
        return jsonify({'success': False, 'error': f'Incorrect PIN - {remaining} {word} left'}), 401

def check_and_award_badges(person, completed_dt):
    """Award any newly earned badges and update the daily streak.

    `completed_dt` is the naive local datetime of the completion event.
    Returns (list_of_new_badge_dicts, current_streak_int).
    """
    newly_earned = []
    today = completed_dt.date()
    hour = completed_dt.hour

    # --- Total-chore-count badges ---
    total_completed = Chore.query.filter_by(assigned_to_id=person.id, completed=True).count()
    for key, threshold in [('first_chore', 1), ('chores_10', 10), ('chores_50', 50), ('chores_100', 100)]:
        if total_completed >= threshold:
            if not PersonBadge.query.filter_by(person_id=person.id, badge_key=key).first():
                db.session.add(PersonBadge(person_id=person.id, badge_key=key))
                newly_earned.append(key)

    # --- Check whether all of today's chores are now done ---
    today_str = today.strftime('%A').lower()
    remaining_q = Chore.query.filter(
        Chore.assigned_to_id == person.id,
        Chore.completed == False,
        Chore.deleted == False,
        (Chore.is_daily == False) | (Chore.due_date <= today)
    ).all()
    remaining_filtered = [
        c for c in remaining_q
        if not c.days_of_week or c.days_of_week.strip() == ''
        or today_str in [d.strip().lower() for d in c.days_of_week.split(',')]
    ]
    all_done_today = len(remaining_filtered) == 0

    # --- Streak update ---
    streak = PersonStreak.query.filter_by(person_id=person.id).first()
    if not streak:
        streak = PersonStreak(person_id=person.id, current_streak=0, longest_streak=0)
        db.session.add(streak)

    # Guard against NULL values in existing / freshly created rows
    cur = streak.current_streak or 0
    best = streak.longest_streak or 0

    current_streak = cur
    if all_done_today:
        yesterday = today - timedelta(days=1)
        if streak.last_completed_date == today:
            pass  # already updated today
        elif streak.last_completed_date == yesterday:
            cur += 1
        else:
            cur = 1
        streak.current_streak = cur
        streak.last_completed_date = today
        streak.longest_streak = max(best, cur)
        current_streak = cur

        # Perfect-day badge (one-time)
        if not PersonBadge.query.filter_by(person_id=person.id, badge_key='perfect_day').first():
            db.session.add(PersonBadge(person_id=person.id, badge_key='perfect_day'))
            newly_earned.append('perfect_day')

        # Early-bird badge (one-time) — all done before noon
        if hour < 12 and not PersonBadge.query.filter_by(person_id=person.id, badge_key='early_bird').first():
            db.session.add(PersonBadge(person_id=person.id, badge_key='early_bird'))
            newly_earned.append('early_bird')

        # Streak milestone badges
        for key, threshold in [('streak_3', 3), ('streak_7', 7), ('streak_30', 30)]:
            if cur >= threshold:
                if not PersonBadge.query.filter_by(person_id=person.id, badge_key=key).first():
                    db.session.add(PersonBadge(person_id=person.id, badge_key=key))
                    newly_earned.append(key)

    db.session.commit()
    return ([{'key': k, **BADGE_DEFINITIONS[k]} for k in newly_earned], current_streak)


def _app_timezone():
    """Timezone for naive chore deadlines and completion timestamps."""
    tz_name = AppSetting.get('timezone', 'UTC') or 'UTC'
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo('UTC')


def _configured_timezone():
    """Zone chosen in Settings, or None when that setting was never saved.

    An unset setting keeps the container clock, so a Docker ``TZ=`` still
    defines the day for installs that have not picked a timezone. Once one is
    saved, that zone is the day boundary: the settings page says it controls
    when chores reset, and due times are already read as wall time in that zone.
    """
    stored = (AppSetting.get('timezone') or '').strip()
    if not stored:
        return None
    try:
        return ZoneInfo(stored)
    except Exception:
        return None


def _family_today():
    """Calendar day the family is on, for reset, the board, and deadlines."""
    tz = _configured_timezone()
    if tz is None:
        return date.today()
    return datetime.now(timezone.utc).astimezone(tz).date()


def _timed_overdue_chore_ids(chores):
    """Ids of open chores whose due time has already passed.

    `index` reuses the name `timezone` for the settings string, so this stays
    outside that function.
    """
    now_utc = datetime.now(timezone.utc)
    return {
        c.id for c in chores
        if c.due_datetime and not c.completed and _chore_is_overdue(c, now_utc)
    }


def _chore_is_overdue(chore, when_utc):
    """Return True when `when_utc` is after the chore's deadline.

    A naive `due_datetime` is a wall time in the app timezone, which is also
    how `date_completed` is stored. Both sides are compared as aware UTC
    instants. Comparing a naive deadline to an aware clock raises TypeError
    and rolls back the completion.

    A date-only deadline is a calendar day on the family's clock. Comparing
    it to the container date marks the chore overdue on the evening it is
    still due wherever the container is ahead of that clock, and the
    completion then saves with no points.
    """
    if when_utc.tzinfo is None:
        when_utc = when_utc.replace(tzinfo=timezone.utc)
    else:
        when_utc = when_utc.astimezone(timezone.utc)

    if chore.due_datetime:
        due = chore.due_datetime
        if due.tzinfo is None:
            due = due.replace(tzinfo=_app_timezone())
        return when_utc > due.astimezone(timezone.utc)

    if chore.due_date:
        tz = _configured_timezone()
        local_day = when_utc.astimezone(tz).date() if tz is not None else when_utc.astimezone().date()
        return local_day > chore.due_date

    return False


def _completion_instant_utc(chore):
    """UTC instant of a stored completion, or None if it was not recorded."""
    completed = chore.date_completed
    if completed is None:
        return None
    if completed.tzinfo is None:
        completed = completed.replace(tzinfo=_app_timezone())
    return completed.astimezone(timezone.utc)


def _chore_counts_toward_today(chore, today):
    """True when this chore is part of today's list, the list the quiz waits on.

    A one-off due on a later day stays on the board but is not today's work.
    An extra job is optional. A repeating chore scheduled for another weekday
    is not today's work either. Overdue chores still count.
    """
    if chore is None or chore.deleted or chore.is_extra:
        return False
    if chore.due_date and chore.due_date > today:
        return False
    raw_days = (chore.days_of_week or '').strip()
    if raw_days:
        today_name = today.strftime('%A').lower()
        days = [part.strip().lower() for part in raw_days.split(',') if part.strip()]
        if today_name not in days:
            return False
    return True


def _quiz_ready_after_completion(person, chore, today=None):
    """True when finishing this chore clears the last chore that counts for today."""
    if person is None or chore is None:
        return False
    if today is None:
        today = _family_today()
    if not _chore_counts_toward_today(chore, today):
        return False
    still_open = Chore.query.filter(
        Chore.assigned_to_id == person.id,
        Chore.completed == False,
        Chore.deleted == False,
    ).all()
    return not any(_chore_counts_toward_today(other, today) for other in still_open)


def _person_for_assignment(assigned_to_id, assigned_to):
    """Resolve the family member a chore or reward is assigned to.

    ``assigned_to`` is a copy of the person's name. Renaming used to leave that
    copy unchanged, so a name lookup missed them and the completion rolled back.
    The id is the stable link.
    """
    person = Person.query.get(assigned_to_id) if assigned_to_id else None
    if person is None and assigned_to:
        person = Person.query.filter_by(name=assigned_to).first()
    return person


@routes_bp.route('/complete_chore', methods=['POST'])
def complete_chore():
    if not session.get('authenticated', False) and not _write_key_request():
        return jsonify({'success': False, 'error': 'Login required'}), 401
    try:
        chore_id = request.json.get('chore_id')
        chore = Chore.query.get(chore_id)
        if not chore:
            return jsonify({
                'success': False,
                'error': 'Chore not found'
            }), 404

        if chore.completed:
            return jsonify({'success': False, 'already_completed': True, 'error': 'This chore is already completed'}), 409

        chore.completed = True
        # Store date_completed in the app's configured timezone
        now_utc = datetime.now(timezone.utc)
        now_local = now_utc.astimezone(_app_timezone())
        chore.date_completed = now_local.replace(tzinfo=None)  # Store as naive local time

        person = _person_for_assignment(chore.assigned_to_id, chore.assigned_to)
        if person and chore.assigned_to != person.name:
            chore.assigned_to = person.name

        points_awarded = 0
        minutes_awarded = 0
        bonus_awarded = 0
        overdue = False
        new_badges = []
        current_streak = 0
        reward_system = AppSetting.get_reward_system()
        if person:
            overdue = _chore_is_overdue(chore, now_utc)

            if not overdue:
                if reward_system == 'tech_time':
                    # Minutes live in the weekly ledger. person.points stays put
                    # so switching back to points or cash restores that balance.
                    minutes_awarded = tech_minutes_for_chore(chore)
                    if minutes_awarded:
                        db.session.add(TechTimeEntry(
                            person_id=person.id,
                            minutes=minutes_awarded,
                            week_start=week_start_for_instant(now_utc),
                            source='chore',
                            chore_id=chore.id,
                        ))
                    award_line = (
                        f"Chore '{chore.title}' was completed and "
                        f"{minutes_awarded} tech time minutes were awarded"
                    )
                    gotify_line = (
                        f"Chore '{chore.title}' was completed by {chore.assigned_to}. "
                        f"{minutes_awarded} tech time minutes awarded."
                    )
                else:
                    person.points = _round_points(person.points + chore.points)
                    points_awarded = _round_points(chore.points)
                    award_line = (
                        f"Chore '{chore.title}' was completed and "
                        f"{points_awarded} points were awarded"
                    )
                    gotify_line = (
                        f"Chore '{chore.title}' was completed by {chore.assigned_to}. "
                        f"{points_awarded} points awarded."
                    )
                db.session.commit()
                session['celebrate_person'] = chore.assigned_to
                if person.avatar:
                    session['celebrate_avatar'] = person.avatar
                else:
                    session['celebrate_avatar'] = 'default_avatar.png'
                log_activity(
                    'chore_completed',
                    award_line,
                    user_name=chore.assigned_to
                )                # --- Gotify notification for completed chores ---
                gotify_notify_chores_completed = AppSetting.get('gotify_notify_chores_completed', 'false') == 'true'
                gotify_url = AppSetting.get('gotify_url', '')
                gotify_token = AppSetting.get('gotify_token', '')
                gotify_notify_people = AppSetting.get('gotify_notify_people', '')
                gotify_notify_people = gotify_notify_people.split(',') if gotify_notify_people else []
                if gotify_notify_chores_completed and gotify_url and gotify_token:
                    if not gotify_notify_people or str(chore.assigned_to_id) in gotify_notify_people:
                        try:
                            requests.post(
                                f"{gotify_url.rstrip('/')}/message?token={gotify_token}",
                                json={
                                    "title": "Chore Completed",
                                    "message": gotify_line,
                                    "priority": 5
                                },
                                timeout=5
                            )
                        except Exception as e:
                            print(f"[Gotify] Error sending chore completed notification: {e}")
                # --- Award badges and update streak ---
                new_badges, current_streak = check_and_award_badges(person, chore.date_completed)
            else:
                db.session.commit()
                if reward_system == 'tech_time':
                    overdue_line = (
                        f"Chore '{chore.title}' was completed but was overdue. "
                        "No tech time awarded."
                    )
                else:
                    overdue_line = (
                        f"Chore '{chore.title}' was completed but was overdue. "
                        "No points awarded."
                    )
                log_activity(
                    'chore_completed',
                    overdue_line,
                    user_name=chore.assigned_to
                )
                new_badges, current_streak = [], 0
        else:
            db.session.commit()

        completed, total = Chore.calculate_weekly_progress(chore.assigned_to)
        tech_minutes = tech_time_balance(person.id) if person else 0
        if reward_system == 'tech_time':
            shown_balance = tech_minutes
        else:
            shown_balance = _round_points(person.points + person.bonus_points) if person else 0

        return jsonify({
            'success': True,
            'assigned_to': chore.assigned_to,
            'chore_title': chore.title,
            'progress': {
                'completed': completed,
                'total': total
            },
            'new_points': shown_balance,
            'points_awarded': _round_points(points_awarded),
            'minutes_awarded': minutes_awarded,
            'tech_minutes': tech_minutes,
            'tech_time_display': format_tech_minutes(tech_minutes),
            'reward_mode': reward_system,
            'bonus_awarded': _round_points(bonus_awarded),
            'overdue': overdue,
            'new_badges': new_badges,
            'current_streak': current_streak,
            'all_done_today': _quiz_ready_after_completion(person, chore),
        })

    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error completing chore: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 400

@routes_bp.route('/undo_complete_chore', methods=['POST'])
def undo_complete_chore():
    if not session.get('authenticated', False) and not _write_key_request():
        return jsonify({'success': False, 'error': 'Login required'}), 401
    try:
        chore_id = request.json.get('chore_id')
        chore = Chore.query.get(chore_id)
        if not chore:
            return jsonify({'success': False, 'error': 'Chore not found'}), 404
        if not chore.completed:
            return jsonify({'success': False, 'error': 'Chore is not completed'}), 400

        # Overdue completions award nothing. Undo must not take points that
        # were never given — the toast still offers Undo in that case.
        completed_at = _completion_instant_utc(chore)
        awarded_points = not _chore_is_overdue(chore, completed_at) if completed_at else True
        reward_system = AppSetting.get_reward_system()

        chore.completed = False
        chore.date_completed = None

        person = _person_for_assignment(chore.assigned_to_id, chore.assigned_to)
        if person and chore.assigned_to != person.name:
            chore.assigned_to = person.name
        if person and awarded_points and reward_system == 'tech_time':
            # Reverse the latest credit this chore still has open. Daily reset
            # leaves earlier days' credits in place, so only today's award is removed.
            open_credit = None
            for entry in TechTimeEntry.query.filter(
                TechTimeEntry.chore_id == chore.id,
                TechTimeEntry.source.in_(('chore', 'undo')),
            ).order_by(TechTimeEntry.id.asc()):
                if entry.source == 'chore' and entry.minutes > 0:
                    open_credit = entry
                elif entry.source == 'undo':
                    open_credit = None
            minutes = 0
            if open_credit is not None:
                minutes = open_credit.minutes
                week_start = open_credit.week_start
            if minutes:
                db.session.add(TechTimeEntry(
                    person_id=person.id,
                    minutes=-minutes,
                    week_start=week_start,
                    source='undo',
                    chore_id=chore.id,
                ))
            db.session.commit()
            log_activity(
                'chore_undone',
                f"Chore '{chore.title}' was undone and {minutes} tech time minutes were deducted",
                user_name=chore.assigned_to
            )
        elif person and awarded_points:
            person.points = _round_points(max(0, person.points - chore.points))
            db.session.commit()
            log_activity(
                'chore_undone',
                f"Chore '{chore.title}' was undone and {chore.points} points were deducted",
                user_name=chore.assigned_to
            )
        else:
            db.session.commit()
            if person:
                if reward_system == 'tech_time':
                    undo_line = (
                        f"Chore '{chore.title}' was undone. No tech time was deducted "
                        "because it was completed overdue."
                    )
                else:
                    undo_line = (
                        f"Chore '{chore.title}' was undone. No points were deducted "
                        "because it was completed overdue."
                    )
                log_activity('chore_undone', undo_line, user_name=chore.assigned_to)

        completed, total = Chore.calculate_weekly_progress(chore.assigned_to)
        tech_minutes = tech_time_balance(person.id) if person else 0
        if reward_system == 'tech_time':
            shown_balance = tech_minutes
        else:
            shown_balance = _round_points(person.points + person.bonus_points) if person else 0
        return jsonify({
            'success': True,
            'assigned_to': chore.assigned_to,
            'chore_id': chore.id,
            'chore_title': chore.title,
            'new_points': shown_balance,
            'tech_minutes': tech_minutes,
            'tech_time_display': format_tech_minutes(tech_minutes),
            'reward_mode': reward_system,
            'progress': {
                'completed': completed,
                'total': total
            }
        })
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error undoing chore completion: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 400

@routes_bp.route('/add_person', methods=['POST'])
def add_person():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        if request.is_json:
            data = request.get_json()
            name = data.get('name', '').strip()
            if not name:
                return jsonify({'success': False, 'error': 'Name is required'}), 400
            names = [name]
        else:
            names = request.form.getlist('people[]')
            if not names:
                name = request.form.get('name', '').strip()
                if not name:
                    return jsonify({'success': False, 'error': 'Name is required'}), 400
                names = [name]

        added_people = []
        for name in names:
            name = name.strip()
            if not name:
                continue
            if Person.query.filter_by(name=name).first():
                continue
            person = Person(name=name)
            db.session.add(person)
            added_people.append(person)

        if not added_people:
            return jsonify({'success': False, 'error': 'No valid new names to add'}), 400

        db.session.commit()

        for person in added_people:
            log_activity('family_member_added', f"Family member '{person.name}' was added to the system")

        return jsonify({
            'success': True,
            'people': [{'id': p.id, 'name': p.name, 'points': p.points, 'avatar': p.avatar, 'color': p.color} for p in added_people]
        })
    except Exception as e:
        db.session.rollback()
        print(f"[add_person] Exception: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@routes_bp.route('/delete_person', methods=['POST'])
def delete_person():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        data = request.get_json()
        print(f"[delete_person] Received data: {data}")
        person_id = data.get('person_id')
        person = Person.query.get(person_id)
        if not person:
            print(f"[delete_person] Person id {person_id} not found.")
            return jsonify({'success': False, 'error': 'Person not found'}), 404
        TechTimeEntry.query.filter_by(person_id=person.id).delete(synchronize_session=False)
        db.session.delete(person)
        db.session.commit()
        log_activity('family_member_deleted', f"Family member '{person.name}' was deleted from the system")
        print(f"[delete_person] Person '{person.name}' deleted successfully.")
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        print(f"[delete_person] Exception: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@routes_bp.route('/activity_log')
def activity_log():
    """Display all activity logs in chronological order (newest first) and provide chart data."""
    try:
        # Get filter parameters
        filter_type = request.args.get('type', '')
        filter_user = request.args.get('user', '')
        
        # Base query
        query = ActivityLog.query
        
        # Apply filters if provided
        if filter_type:
            query = query.filter(ActivityLog.type == filter_type)
        if filter_user:
            query = query.filter(ActivityLog.user_name == filter_user)
        
        # Get all logs ordered by date (newest first)
        logs = query.order_by(ActivityLog.date.desc()).all()
        # Convert timestamps from their UTC storage representation to the
        # family timezone selected in Settings.
        timezone_name = AppSetting.get('timezone', os.getenv('TZ', 'UTC'))
        try:
            display_timezone = ZoneInfo(timezone_name)
        except Exception:
            display_timezone = timezone.utc
        for lg in logs:
            # Ensure datetime is timezone-aware in UTC
            if lg.date.tzinfo is None:
                aware = lg.date.replace(tzinfo=timezone.utc)
            else:
                aware = lg.date.astimezone(timezone.utc)
            lg.local_date = aware.astimezone(display_timezone)
        
        # Get unique types and users for filter dropdowns
        all_types = db.session.query(ActivityLog.type).distinct().all()
        all_users = db.session.query(ActivityLog.user_name).filter(ActivityLog.user_name.isnot(None)).distinct().all()
        
        activity_types = [t[0] for t in all_types]
        activity_users = [u[0] for u in all_users]

        # --- CHART DATA SECTION ---

        # 1. Chores Completed by Person
        people = Person.query.all()
        chores_by_person_raw = {p.name: 0 for p in people}
        completed_chores = Chore.query.filter(
            Chore.completed == True,
            Chore.deleted == False
        ).all()
        for chore in completed_chores:
            person_name = chore.assigned_to
            if person_name in chores_by_person_raw:
                chores_by_person_raw[person_name] += 1

        # Convert chores_by_person to Chart.js pie chart data format
        chores_by_person = {
            'labels': list(chores_by_person_raw.keys()),
            'datasets': [{
                'data': list(chores_by_person_raw.values()),
                'backgroundColor': [
                    '#FF6384', '#36A2EB', '#FFCE56', '#8BC34A',
                    '#FF9800', '#9C27B0', '#607D8B', '#795548'
                ],
                'hoverBackgroundColor': [
                    '#FF6384', '#36A2EB', '#FFCE56', '#8BC34A',
                    '#FF9800', '#9C27B0', '#607D8B', '#795548'
                ]
            }]
        }

        # 2. Monthly Summary (Chores per Person)
        today_date = date.today()
        first_of_month = today_date.replace(day=1)
        monthly_chores_by_person_raw = defaultdict(int)
        for chore in completed_chores:
            if chore.date_completed and chore.date_completed.date() >= first_of_month:
                if chore.assigned_to:
                    monthly_chores_by_person_raw[chore.assigned_to] += 1

        # Convert monthly_chores_by_person to Chart.js bar chart data format
        monthly_chores_by_person = {
            'labels': list(monthly_chores_by_person_raw.keys()),
            'datasets': [{
                'label': 'Chores Completed',
                'data': list(monthly_chores_by_person_raw.values()),
                'backgroundColor': '#36A2EB'
            }]
        }

        # 3. Top Tasks Trend (per Person, last 4 weeks)
        trend_weeks = []
        week_starts = []
        for i in range(4, 0, -1):
            week_start = today_date - timedelta(days=today_date.weekday() + 7 * (i - 1))
            week_starts.append(week_start)
            trend_weeks.append(week_start.strftime('%Y-%m-%d'))

        person_task_week_counts = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))
        for chore in completed_chores:
            if chore.assigned_to and chore.date_completed:
                for idx, week_start in enumerate(week_starts):
                    week_end = week_start + timedelta(days=6)
                    if week_start <= chore.date_completed.date() <= week_end:
                        person_task_week_counts[chore.assigned_to][chore.title][idx] += 1

        # Convert top_tasks_trend to Chart.js line chart data format
        top_tasks_trend = {
            person: {
                'labels': trend_weeks,
                'datasets': []
            } for person in person_task_week_counts.keys()
        }
        color_palette = [
            '#FF6384', '#36A2EB', '#FFCE56', '#8BC34A',
            '#FF9800', '#9C27B0', '#607D8B', '#795548'
        ]
        for person, task_counts in person_task_week_counts.items():
            task_totals = {task: sum(counts) for task, counts in task_counts.items()}
            top_tasks = sorted(task_totals.items(), key=lambda x: x[1], reverse=True)[:3]
            for idx, (task, _) in enumerate(top_tasks):
                color = color_palette[idx % len(color_palette)]
                top_tasks_trend[person]['datasets'].append({
                    'label': task,
                    'data': task_counts[task],
                    'borderColor': color,
                    'backgroundColor': color,
                    'fill': False,
                    'tension': 0.1
                })

        # 4. All Chores Each Year
        chores_per_year = defaultdict(int)
        for chore in completed_chores:
            if chore.date_completed:
                year = chore.date_completed.year
                chores_per_year[year] += 1

        # Convert defaultdicts to dicts for JSON serialization in Jinja
        monthly_chores_by_person = dict(monthly_chores_by_person)
        chores_per_year = dict(chores_per_year)

        reward_system = AppSetting.get_reward_system()
        return render_template(
            'activity_log.html', 
            activity_logs=logs,
            activity_types=activity_types,
            activity_users=activity_users,
            current_type_filter=filter_type,
            current_user_filter=filter_user,
            chores_by_person=chores_by_person,
            monthly_chores_by_person=monthly_chores_by_person,
            top_tasks_trend=top_tasks_trend,
            trend_weeks=trend_weeks,
            chores_per_year=chores_per_year,
            reward_system=reward_system
        )
    except Exception as e:
        log_activity('system_error', f"Error loading activity log: {str(e)}")
        # Always pass chart variables as empty to avoid template errors
        return render_template(
            'activity_log.html',
            activity_logs=[],
            error=str(e),
            activity_types=[],
            activity_users=[],
            current_type_filter='',
            current_user_filter='',
            chores_by_person={},
            monthly_chores_by_person={},
            top_tasks_trend={},
            trend_weeks=[],
            chores_per_year={}
        )

    db.session.commit()


def _notification_chore_is_open_today(chore, today):
    """Repeating chores only belong in the bell on a day they actually run.

    The board hides a weekday chore on the weekend, and skipping a chore for
    today pushes its due date to tomorrow. The due time can still sit on
    today, which made the bell list those chores as due.
    """
    if not chore.is_daily:
        return True
    chore_date = chore.due_date
    if isinstance(chore_date, datetime):
        chore_date = chore_date.date()
    if chore_date is not None and chore_date > today:
        return False
    raw_days = (chore.days_of_week or '').strip()
    if not raw_days:
        return True
    today_name = today.strftime('%A').lower()
    scheduled = {part.strip().lower() for part in raw_days.split(',') if part.strip()}
    return today_name in scheduled


_SERVICE_KM_SOON = 2500


def _reminder_window(item):
    """Days of notice configured on the document or car. Defaults to 30."""
    try:
        days = int(item.reminder_days or 30)
    except (TypeError, ValueError):
        days = 30
    return max(1, min(365, days))


def _latest_service_log(services):
    """The most recent visit. A dated log beats an undated one; a later id breaks ties."""
    if not services:
        return None

    def _key(service):
        return (
            service.service_date is not None,
            service.service_date or date.min,
            service.id or 0,
        )

    return max(services, key=_key)


def _effective_service_target(car, services):
    """Next service date, target km, and current km, matching the car card.

    An older receipt stores the interval that followed that visit. Using the
    earliest of those dates made a later visit look overdue, and clearing the
    plan on the car put the same old date back.
    """
    if car.next_service_explicit:
        next_date = car.next_service_date
        next_km = car.next_service_mileage
    else:
        latest = _latest_service_log(services)
        next_date = car.next_service_date or (latest.next_service_date if latest else None)
        if car.next_service_mileage is not None:
            next_km = car.next_service_mileage
        elif latest is not None:
            next_km = latest.next_service_mileage
        else:
            next_km = None
    odo = car.current_odometer
    mileages = [s.mileage for s in services if s.mileage is not None]
    if mileages:
        peak = max(mileages)
        odo = peak if odo is None else max(odo, peak)
    return next_date, next_km, odo


@routes_bp.route('/api/notifications', methods=['GET'])
def api_notifications():
    """Header bell feed: overdue/due-soon alerts plus recent activity."""
    from collections import defaultdict
    from models import OrganiseItem, VehicleService, Chore, ActivityLog

    today = _family_today()
    alerts = []

    def _days_label(days):
        if days < 0:
            return f"{abs(days)}d overdue"
        if days == 0:
            return 'Due today'
        return f"{days}d away"

    def _car_label(item):
        if not item:
            return ''
        parts = [str(p) for p in (item.vehicle_year, item.vehicle_make, item.vehicle_model) if p]
        name = ' '.join(parts) if parts else (item.title or 'Car')
        if item.vehicle_rego:
            return f"{name} · {item.vehicle_rego}"
        return name

    try:
        org_items = OrganiseItem.query.all()
        by_id = {item.id: item for item in org_items}
        services_by_car = defaultdict(list)
        for svc in VehicleService.query.all():
            services_by_car[svc.organise_item_id].append(svc)

        for item in org_items:
            if item.archived or item.paid or not item.due_date:
                continue
            days = (item.due_date - today).days
            if days > _reminder_window(item):
                continue
            parent = by_id.get(item.parent_id) if item.parent_id else None
            scope = _car_label(parent) if parent else (item.category or 'Organise')
            alerts.append({
                'id': f'org-{item.id}',
                'kind': 'organise',
                'severity': 'overdue' if days < 0 else 'due_soon',
                'title': item.title,
                'detail': f"{scope} · {_days_label(days)}",
                'due_date': item.due_date.isoformat(),
                'days': days,
                'target': 'organise-section',
                'admin_only': True,
            })

        for car in org_items:
            if car.archived or car.parent_id or car.category != 'Car':
                continue
            next_date, next_km, odo = _effective_service_target(car, services_by_car.get(car.id, []))
            date_days = (next_date - today).days if next_date else None
            remaining = (next_km - odo) if (next_km is not None and odo is not None) else None
            date_due = date_days is not None and date_days <= _reminder_window(car)
            km_due = remaining is not None and remaining <= _SERVICE_KM_SOON
            if not date_due and not km_due:
                continue
            reasons = []
            if date_due:
                reasons.append(_days_label(date_days))
            if km_due:
                if remaining <= 0:
                    reasons.append(f"{abs(remaining):,} km overdue" if remaining else "0 km to go")
                else:
                    reasons.append(f"{remaining:,} km to go")
            overdue = (date_days is not None and date_days < 0) or (remaining is not None and remaining <= 0)
            if date_due:
                sort_days = date_days
            elif remaining is not None and remaining <= 0:
                sort_days = 0
            else:
                sort_days = min(_reminder_window(car), 7)
            alerts.append({
                'id': f'svc-car-{car.id}',
                'kind': 'service',
                'severity': 'overdue' if overdue else 'due_soon',
                'title': 'Service',
                'detail': f"{_car_label(car)} · {' · '.join(reasons)}",
                'due_date': next_date.isoformat() if next_date else None,
                'days': sort_days,
                'target': 'organise-section',
                'admin_only': True,
            })

        chores = Chore.query.filter_by(completed=False, deleted=False).all()
        for chore in chores:
            if not _notification_chore_is_open_today(chore, today):
                continue
            due = None
            if chore.due_datetime:
                due = chore.due_datetime.date() if hasattr(chore.due_datetime, 'date') else chore.due_datetime
            elif chore.due_date and not chore.is_daily:
                due = chore.due_date
            if not due:
                continue
            days = (due - today).days
            if days > 7:
                continue
            # A due time is the deadline that stops points. The calendar day
            # can still be today after that time, which left the bell saying
            # "Due soon" for a chore that is already overdue.
            past_time = (
                days >= 0
                and chore.due_datetime is not None
                and _chore_is_overdue(chore, datetime.now(timezone.utc))
            )
            who = chore.assigned_to or 'Unassigned'
            alerts.append({
                'id': f'chore-{chore.id}',
                'kind': 'chore',
                'severity': 'overdue' if days < 0 or past_time else 'due_soon',
                'title': chore.title,
                'detail': f"{who} · {'Past due' if past_time else _days_label(days)}",
                'due_date': due.isoformat(),
                'days': days,
                'target': 'kanban',
                'admin_only': False,
            })

        alerts.sort(key=lambda a: (0 if a['severity'] == 'overdue' else 1, a['days']))
        # Car rego, service dates, and other organise alerts are marked admin_only.
        # The bell used to hide those only in JavaScript. The read-only API key
        # belongs to the owner, so it sees the same alerts an adult session sees.
        if not sees_adult_alerts():
            alerts = [a for a in alerts if not a.get('admin_only')]

        tz_name = AppSetting.get('timezone', 'UTC')
        try:
            tzinfo = ZoneInfo(tz_name)
        except Exception:
            tzinfo = timezone.utc
        logs = ActivityLog.query.order_by(ActivityLog.date.desc()).limit(12).all()
        recent = []
        for lg in logs:
            raw = lg.date
            if raw is None:
                continue
            if raw.tzinfo is None:
                aware = raw.replace(tzinfo=timezone.utc)
            else:
                aware = raw.astimezone(timezone.utc)
            local = aware.astimezone(tzinfo)
            recent.append({
                'id': lg.id,
                'type': lg.type,
                'description': lg.description,
                'user_name': lg.user_name,
                'date': local.isoformat(),
                'date_label': local.strftime('%d %b · %I:%M %p').lstrip('0').replace(' 0', ' '),
            })

        overdue_count = sum(1 for a in alerts if a['severity'] == 'overdue')
        return jsonify({
            'success': True,
            'alerts': alerts,
            'recent': recent,
            'alert_count': len(alerts),
            'overdue_count': overdue_count,
        })
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/delete_reward', methods=['POST'])
def delete_reward():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        data = request.get_json()
        reward_id = data.get('reward_id')
        if not reward_id:
            return jsonify({'success': False, 'error': 'Reward ID required'}), 400
        reward = Reward.query.get(reward_id)
        if not reward:
            return jsonify({'success': False, 'error': 'Reward not found'}), 404
        db.session.delete(reward)
        db.session.commit()
        log_activity('reward_deleted', f"Reward '{reward.title}' was deleted.", user_name=reward.assigned_to)
        return jsonify({'success': True, 'message': 'Reward deleted successfully'})
    except Exception as e:
        db.session.rollback()
        print(f"[delete_reward] Exception: {e}")
        log_activity('system_error', f"Error deleting reward: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500



@routes_bp.route('/award_bonus_points', methods=['POST'])
def award_bonus_points():
    try:
        data = request.get_json()
        person_id = data.get('person_id')
        bonus_points = data.get('bonus_points')

        if not person_id or bonus_points is None:
            return jsonify({'success': False, 'message': 'Missing person_id or bonus_points'}), 400

        # Get bonus settings
        bonus_mode = AppSetting.get('bonus_mode', 'static')
        bonus_static = AppSetting.get('bonus_static')
        bonus_min = AppSetting.get('bonus_min')
        bonus_max = AppSetting.get('bonus_max')
        bonus_once_per_day = AppSetting.get('bonus_once_per_day', 'true').lower() == 'true'
        quiz_correct = bool(data.get('quiz_correct'))
        reward_system = AppSetting.get_reward_system()
        quiz_minutes = ensure_quiz_correct_minutes()

        # A right answer in Tech Time pays the quiz amount, not the smaller
        # all-chores bonus. Skip and a wrong answer still use that bonus.
        if quiz_correct and reward_system == 'tech_time':
            if float(bonus_points) != float(quiz_minutes):
                return jsonify({
                    'success': False,
                    'message': f'A correct quiz awards {quiz_minutes} minutes.',
                }), 400
        elif bonus_mode == 'none':
            return jsonify({'success': False, 'message': 'No bonus points mode is enabled.'}), 400
        elif bonus_mode == 'static':
            try:
                allowed = float(bonus_static)
            except (TypeError, ValueError):
                allowed = 10  # fallback default
            if float(bonus_points) != allowed:
                return jsonify({'success': False, 'message': f'Bonus must be exactly {allowed} points.'}), 400
        elif bonus_mode == 'range':
            try:
                min_val = float(bonus_min)
                max_val = float(bonus_max)
            except (TypeError, ValueError):
                min_val, max_val = 2, 8  # fallback default
            if not (min_val <= float(bonus_points) <= max_val):
                return jsonify({'success': False, 'message': f'Bonus must be between {min_val} and {max_val} points.'}), 400
        else:
            return jsonify({'success': False, 'message': 'Invalid bonus mode.'}), 400

        # Find the person in your database
        person = Person.query.get(person_id)
        if not person:
            return jsonify({'success': False, 'message': 'Person not found'}), 404

        # Import datetime and timezone modules for use throughout function
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo

        # Check if bonus_once_per_day is enabled and if bonus was already awarded today (in selected timezone)
        if bonus_once_per_day and person.last_bonus_awarded:
            # AppSetting already imported at top
            # Get preferred timezone from settings, default to UTC
            tz_name = AppSetting.get('timezone', 'UTC')
            try:
                tz = ZoneInfo(tz_name)
            except Exception:
                tz = timezone.utc
            now = datetime.now(timezone.utc).astimezone(tz)
            last_awarded = person.last_bonus_awarded
            # Ensure last_awarded is timezone-aware in UTC, then convert
            if last_awarded.tzinfo is None:
                last_awarded = last_awarded.replace(tzinfo=timezone.utc)
            last_awarded_local = last_awarded.astimezone(tz)
            if last_awarded_local.date() == now.date():
                return jsonify({'success': False, 'message': 'Bonus points already awarded today.'}), 400

        bonus_points_value = _round_points(float(bonus_points))
        reward_system = AppSetting.get_reward_system()
        if reward_system == 'tech_time':
            # Bonus uses the active currency. Points and cash balances stay as they were.
            minutes = minutes_from_points(bonus_points_value)
            if minutes:
                db.session.add(TechTimeEntry(
                    person_id=person.id,
                    minutes=minutes,
                    week_start=current_tech_week_start(),
                    source='bonus',
                ))
            person.last_bonus_awarded = datetime.now(timezone.utc)
            db.session.commit()
            balance = tech_time_balance(person.id)
            if quiz_correct:
                bonus_note = f"{minutes} quiz bonus screen minutes were awarded to {person.name}"
            else:
                bonus_note = f"{minutes} bonus tech time minutes were awarded to {person.name}"
            log_activity(
                'bonus_points_awarded',
                bonus_note,
                user_name=person.name
            )
            return jsonify({
                'success': True,
                'new_points': balance,
                'bonus_awarded': minutes,
                'tech_minutes': balance,
                'tech_time_display': format_tech_minutes(balance),
                'reward_mode': reward_system,
            })
        # Add bonus points to permanent points and reset bonus_points
        person.points = _round_points(person.points + bonus_points_value)
        person.bonus_points = 0
        person.last_bonus_awarded = datetime.now(timezone.utc)
        db.session.commit()
        # Log the bonus points activity
        log_activity(
            'bonus_points_awarded',
            f"{bonus_points_value} bonus points were awarded to {person.name}",
            user_name=person.name
        )
        return jsonify({
            'success': True,
            'new_points': _round_points(person.points),
            'bonus_awarded': bonus_points_value
        })

    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500

@routes_bp.route('/log_quiz_result', methods=['POST'])
def log_quiz_result():
    """
    Log quiz completion results to the activity log.
    Expects: person_id, result ('correct', 'incorrect', or 'skipped'), question (optional)
    """
    try:
        data = request.get_json()
        person_id = data.get('person_id')
        result = data.get('result')  # 'correct', 'incorrect', or 'skipped'
        question = data.get('question', 'Quiz question')  # Optional question text

        if not person_id or not result:
            return jsonify({'success': False, 'message': 'Missing person_id or result'}), 400

        if result not in ['correct', 'incorrect', 'skipped']:
            return jsonify({'success': False, 'message': 'Invalid result. Must be correct, incorrect, or skipped'}), 400

        # Find the person
        person = Person.query.get(person_id)
        if not person:
            return jsonify({'success': False, 'message': 'Person not found'}), 404

        # Log the quiz result
        result_emojis = {
            'correct': '✅',
            'incorrect': '❌', 
            'skipped': '⏭️'
        }
        emoji = result_emojis.get(result, '')
        
        log_activity(
            'quiz_completed',
            f"{person.name} {result} the daily quiz {emoji}",
            user_name=person.name
        )

        return jsonify({'success': True, 'message': 'Quiz result logged'})

    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500

@routes_bp.route('/add_chore', methods=['POST'])
def add_chore():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        if request.is_json:
            data = request.get_json()
            title = data.get('title')
            assigned_to = data.get('assigned_to')
            points = float(data.get('points', 1))
            is_daily = str(data.get('is_daily', '')).lower() in ('on', 'true', '1')
            due_datetime_str = data.get('due_datetime')
            days_of_week = data.get('days_of_week', [])
        else:
            title = request.form.get('title')
            assigned_to = request.form.get('assigned_to')
            points = float(request.form.get('points', 1))
            is_daily = request.form.get('is_daily', '').lower() in ('on', 'true', '1')
            due_datetime_str = request.form.get('due_datetime')
            days_of_week = request.form.getlist('days_of_week')
        
        if not title or not assigned_to:
            return jsonify(success=False, error="Title and Assigned To are required fields.")
        
        # Parse due_datetime if provided
        due_datetime = None
        if due_datetime_str:
            from datetime import datetime
            try:
                due_datetime = datetime.fromisoformat(due_datetime_str)
            except ValueError:
                return jsonify(success=False, error="Invalid due date/time format.")
        
        # Look up the person by name
        person = Person.query.filter_by(name=assigned_to).first()
        if not person:
            return jsonify(success=False, error="Assigned person not found.")

        # Remove forced zeroing of points if due_datetime is not set
        # if not due_datetime:
        #     points = 0

        # Normalize days_of_week to lowercase and trimmed
        if days_of_week:
            days_of_week = [d.strip().lower() for d in days_of_week]
            days_of_week_str = ','.join(days_of_week)
            is_daily = True  # Force is_daily True if days_of_week is set
        else:
            days_of_week_str = None
        icon = None
        if request.is_json:
            raw_icon = str(data.get('icon', '') or '').strip()
            if raw_icon:
                icon = raw_icon[:20]
        new_chore = Chore(
            title=title,
            assigned_to=person.name,
            assigned_to_id=person.id,
            points=points,
            is_daily=is_daily,
            completed=False,
            date_completed=None,
            due_date=due_datetime.date() if due_datetime else (_family_today() if is_daily else None),
            due_datetime=due_datetime,
            days_of_week=days_of_week_str,
            icon=icon
        )
        
        db.session.add(new_chore)
        db.session.commit()

        # --- Gotify notification for new chore ---
        from models import AppSetting
        gotify_url = AppSetting.get('gotify_url', '')
        gotify_token = AppSetting.get('gotify_token', '')
        gotify_notify_new_chore = AppSetting.get('gotify_notify_new_chore', 'true') == 'true'
        gotify_notify_people = AppSetting.get('gotify_notify_people', '')
        gotify_notify_people = gotify_notify_people.split(',') if gotify_notify_people else []
        if gotify_notify_new_chore and gotify_url and gotify_token:
            try:
                # Only notify if assigned_to is in notify list, or if list is empty
                if not gotify_notify_people or assigned_to in gotify_notify_people:
                    msg = f"New chore '{title}' assigned to {assigned_to} (worth {points} points) has been added."
                    import requests
                    requests.post(
                        f"{gotify_url.rstrip('/')}/message?token={gotify_token}",
                        json={
                            "title": "New Chore Added",
                            "message": msg,
                            "priority": 5
                        },
                        timeout=5
                    )
            except Exception as e:
                print(f"[Gotify] Error sending new chore notification: {e}")
        
        # Log the activity
        chore_type = "daily chore" if is_daily else "chore"
        log_activity(
            'chore_added',
            f"{chore_type.title()} '{title}' worth {points} points was added for {assigned_to}",
            user_name=assigned_to
        )
        
        return jsonify({
            'success': True,
            'chore_id': new_chore.id,
            'is_daily': new_chore.is_daily
        })
        
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error adding chore: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 400
    
@routes_bp.route('/upload_avatar/<int:person_id>', methods=['POST'])
def upload_avatar(person_id):
    _guard = _adult_required()
    if _guard:
        return _guard
    person = Person.query.get(person_id)
    if not person:
        return jsonify(success=False, message="Person not found")

    if 'avatar' not in request.files:
        return jsonify(success=False, message="No file uploaded")

    file = request.files['avatar']
    if file.filename == '':
        return jsonify(success=False, message="No file selected")

    if file and allowed_file(file.filename):
        # Ensure the upload folder exists
        upload_folder = os.path.join(current_app.root_path, current_app.config.get('UPLOAD_FOLDER', UPLOAD_FOLDER))
        os.makedirs(upload_folder, exist_ok=True)
        
        # Generate a unique filename
        ext = os.path.splitext(secure_filename(file.filename))[1]
        unique_filename = f"{person_id}_{uuid.uuid4().hex}{ext}"
        filepath = os.path.join(upload_folder, unique_filename)
        file.save(filepath)
        
        # Optionally, delete the old avatar file if it exists and isn't a default
        if person.avatar and not person.avatar.startswith('default_'):
            old_path = os.path.join(upload_folder, person.avatar)
            if os.path.exists(old_path):
                try:
                    os.remove(old_path)
                except Exception:
                    pass

        person.avatar = unique_filename
        db.session.commit()
        
        # Log the activity
        log_activity(
            'avatar_updated',
            f"Avatar was updated for {person.name}",
            user_name=person.name
        )

        # Add cache-busting query param
        avatar_url = url_for('static', filename=f'uploads/{unique_filename}') + f'?v={uuid.uuid4().hex[:8]}'
        return jsonify(success=True, avatar_url=avatar_url)
    else:
        return jsonify(success=False, message="Invalid file type")

@routes_bp.route('/profile/<int:person_id>')
def profile(person_id):
    person = Person.query.get_or_404(person_id)
    streak = PersonStreak.query.filter_by(person_id=person_id).first()
    earned_keys = {b.badge_key for b in PersonBadge.query.filter_by(person_id=person_id).all()}
    all_badges = [
        {
            'key': key,
            'emoji': bd['emoji'],
            'name': bd['name'],
            'desc': bd['desc'],
            'earned': key in earned_keys,
        }
        for key, bd in BADGE_DEFINITIONS.items()
    ]
    total_completed = Chore.query.filter_by(assigned_to_id=person_id, completed=True).count()
    reward_system = AppSetting.get_reward_system()
    return render_template(
        'profile.html',
        person=person,
        streak=streak,
        all_badges=all_badges,
        earned_count=len(earned_keys),
        total_badges=len(BADGE_DEFINITIONS),
        total_completed=total_completed,
        reward_system=reward_system,
        tech_minutes=tech_time_balance(person.id) if reward_system == 'tech_time' else None,
    )

@routes_bp.route('/settings', methods=['GET', 'POST'])
def settings():
    _page_guard = _adult_page_required()
    if _page_guard:
        return _page_guard
    import bcrypt
    from models import Person  # AppSetting already imported at top
    error = None
    success = None
    if request.method == 'POST':
        # Handle JSON API requests (toggle_admin, set_person_pin) from settings page
        if request.is_json:
            data = request.get_json()
            action = data.get('action')
            _guard = _adult_required()
            if _guard:
                return _guard
            if action == 'toggle_admin':
                person_id = data.get('person_id')
                is_admin_val = data.get('is_admin', False)
                if not person_id:
                    return jsonify({'success': False, 'error': 'Person ID is required.'}), 400
                person = Person.query.get(int(person_id))
                if not person:
                    return jsonify({'success': False, 'error': 'Person not found.'}), 404
                person.is_admin = bool(is_admin_val)
                db.session.commit()
                role = 'adult' if is_admin_val else 'child'
                log_activity('settings_updated', f"{person.name} set as {role}", user_name=person.name)
                return jsonify({'success': True, 'message': f'{person.name} is now a {role} account.'})
            elif action == 'set_person_pin':
                person_id = data.get('person_id')
                new_pin = str(data.get('new_pin', '')).strip()
                if not person_id or not new_pin:
                    return jsonify({'success': False, 'error': 'Person ID and new PIN are required.'}), 400
                if not acceptable_secret(new_pin):
                    return jsonify({'success': False, 'error': 'PIN must be 4 to 64 characters.'}), 400
                person = Person.query.get(int(person_id))
                if not person:
                    return jsonify({'success': False, 'error': 'Person not found.'}), 404
                person.set_pin(new_pin)
                db.session.commit()
                log_activity('settings_updated', f"PIN set for {person.name}", user_name=person.name)
                return jsonify({'success': True, 'message': f'PIN updated for {person.name}.'})
            else:
                return jsonify({'success': False, 'error': 'Unknown action.'}), 400
        # Save reward system setting and redirect to index for immediate effect
        if 'reward_system' in request.form:
            new_system = request.form.get('reward_system')
            try:
                AppSetting.set_reward_system(new_system)
                if new_system == 'tech_time':
                    raise_extra_chore_screen_time()
                db.session.commit()
                return redirect(url_for('routes.index'))
            except Exception as e:
                error = f"Failed to set reward system: {e}"
        # Save bonus points settings
        elif 'bonus_mode' in request.form:
            bonus_mode = request.form.get('bonus_mode', 'static')
            AppSetting.set('bonus_mode', bonus_mode)
            if bonus_mode == 'static':
                AppSetting.set('bonus_static', request.form.get('bonus_static', '10'))
                AppSetting.set('bonus_min', '')
                AppSetting.set('bonus_max', '')
            elif bonus_mode == 'range':
                AppSetting.set('bonus_min', request.form.get('bonus_min', '2'))
                AppSetting.set('bonus_max', request.form.get('bonus_max', '8'))
                AppSetting.set('bonus_static', '')
            # Save the new bonus_once_per_day checkbox value
            bonus_once_per_day = request.form.get('bonus_once_per_day')
            if bonus_once_per_day == 'on':
                AppSetting.set('bonus_once_per_day', 'true')
            else:
                AppSetting.set('bonus_once_per_day', 'false')
            # Save the quiz questions enabled setting
            quiz_questions_enabled = request.form.get('quiz_questions_enabled')
            if quiz_questions_enabled == 'on':
                AppSetting.set('quiz_questions_enabled', 'true')
            else:
                AppSetting.set('quiz_questions_enabled', 'false')
            log_activity('settings_updated', f"Bonus points configuration was updated")
            success = 'Bonus points settings saved.'
        elif 'gotify_url' in request.form and 'gotify_token' in request.form:
            gotify_url = request.form.get('gotify_url', '').strip()
            gotify_token = request.form.get('gotify_token', '').strip()
            AppSetting.set('gotify_url', gotify_url)
            AppSetting.set('gotify_token', gotify_token)
            # Gotify notification preferences
            gotify_notify_chores_completed = 'gotify_notify_chores_completed' in request.form
            gotify_notify_due_chores_expired = 'gotify_notify_due_chores_expired' in request.form
            gotify_notify_people = request.form.getlist('gotify_notify_people')
            gotify_notify_rewards_added = 'gotify_notify_rewards_added' in request.form
            gotify_notify_rewards_redeemed = 'gotify_notify_rewards_redeemed' in request.form
            AppSetting.set('gotify_notify_chores_completed', str(gotify_notify_chores_completed).lower())
            AppSetting.set('gotify_notify_due_chores_expired', str(gotify_notify_due_chores_expired).lower())
            AppSetting.set('gotify_notify_people', ','.join(gotify_notify_people))
            AppSetting.set('gotify_notify_rewards_added', str(gotify_notify_rewards_added).lower())
            AppSetting.set('gotify_notify_rewards_redeemed', str(gotify_notify_rewards_redeemed).lower())
            log_activity('settings_updated', f"Gotify settings updated")
            success = "Gotify settings saved."
        elif 'chores' in request.form:
            chores = request.form.get('chores').split(',')
            log_activity('settings_updated', f"Chores configuration was updated")
        elif 'reset_day' in request.form:
            reset_day = int(request.form.get('reset_day'))
            log_activity('settings_updated', f"Reset day was changed to {reset_day}")
        elif 'set_master_pin' in request.form:
            # First-time set when no master PIN exists — no current PIN needed
            new_pin = request.form.get('new_pin', '').strip()
            confirm_pin = request.form.get('confirm_pin', '').strip()
            if not new_pin or not confirm_pin:
                error = 'Both fields are required.'
            elif not acceptable_secret(new_pin):
                error = 'PIN must be 4 to 64 characters.'
            elif new_pin != confirm_pin:
                error = 'PINs do not match.'
            else:
                hashed = bcrypt.hashpw(new_pin.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
                AppSetting.set('master_pin', hashed)
                db.session.commit()
                log_activity('master_pin_changed', 'App PIN was set')
                success = 'App PIN set successfully.'
        elif 'change_pin' in request.form:
            current_pin = request.form.get('current_pin')
            new_pin = request.form.get('new_pin')
            confirm_pin = request.form.get('confirm_pin')

            master_pin = AppSetting.get('master_pin')

            print(f"[settings] change_pin POST received: current_pin={current_pin}, new_pin={new_pin}, confirm_pin={confirm_pin}, stored_master_pin={master_pin}")

            if not current_pin or not new_pin or not confirm_pin:
                error = "All fields are required."
            elif new_pin != confirm_pin:
                error = "New PIN and confirmation do not match."
            elif not acceptable_secret(new_pin):
                error = "PIN must be 4 to 64 characters."
            elif not pin_matches(current_pin, master_pin):
                error = "Current PIN is incorrect."
            else:
                hashed_new_pin = bcrypt.hashpw(new_pin.encode('utf-8'), bcrypt.gensalt())
                hashed_new_pin_str = hashed_new_pin.decode('utf-8')
                AppSetting.set('master_pin', hashed_new_pin_str)
                db.session.commit()
                log_activity('master_pin_changed', "Master PIN was changed")
                success = "Master PIN changed successfully."
        elif 'timezone' in request.form:
            timezone = request.form.get('timezone')
            if timezone:
                AppSetting.set('timezone', timezone)
                db.session.commit()
                log_activity('settings_updated', f"Timezone was changed to {timezone}")
                success = f"Timezone changed to {timezone}"
        elif 'google_calendar_settings' in request.form and is_google_calendar_feature_enabled():
            google_calendar_enabled = 'google_calendar_enabled' in request.form
            google_calendar_api_key = request.form.get('google_calendar_api_key', '').strip()
            google_calendar_id = request.form.get('google_calendar_id', '').strip()
            google_calendar_color_rules = request.form.get('google_calendar_color_rules', '').strip()
            google_calendar_max_results = _safe_int(request.form.get('google_calendar_max_results', '8'), 8, 1, 100)
            google_calendar_days_ahead = _safe_int(request.form.get('google_calendar_days_ahead', '14'), 14, 1, 60)
            google_calendar_refresh_minutes = _safe_int(request.form.get('google_calendar_refresh_minutes', '10'), 10, 1, 60)

            # Validate: API key must not be a URL
            if google_calendar_api_key.startswith('http') or 'calendar.google.com' in google_calendar_api_key:
                error = (
                    'Google Calendar: The API Key field contains a URL, not a key. '
                    'A Google API key starts with "AIzaSy…". '
                    'Use the "Extract Calendar ID from share URL" helper to get your Calendar ID instead.'
                )
            else:
                AppSetting.set('google_calendar_enabled', 'true' if google_calendar_enabled else 'false')
                AppSetting.set('google_calendar_api_key', google_calendar_api_key)
                AppSetting.set('google_calendar_id', google_calendar_id)
                AppSetting.set('google_calendar_color_rules', google_calendar_color_rules)
                AppSetting.set('google_calendar_max_results', str(google_calendar_max_results))
                AppSetting.set('google_calendar_days_ahead', str(google_calendar_days_ahead))
                AppSetting.set('google_calendar_refresh_minutes', str(google_calendar_refresh_minutes))
                log_activity('settings_updated', 'Google Calendar settings were updated')
                success = 'Google Calendar settings saved.'
        elif 'set_person_pin' in request.form:
            person_id = request.form.get('person_id')
            new_pin = request.form.get('new_pin', '').strip()
            if not person_id or not new_pin:
                error = 'Person ID and new PIN are required.'
            elif not acceptable_secret(new_pin):
                error = 'PIN must be 4 to 64 characters.'
            else:
                person = Person.query.get(int(person_id))
                if not person:
                    error = 'Person not found.'
                else:
                    person.set_pin(new_pin)
                    db.session.commit()
                    log_activity('settings_updated', f"PIN set for {person.name}", user_name=person.name)
                    success = f'PIN updated for {person.name}.'
        elif 'toggle_admin' in request.form:
            person_id = request.form.get('person_id')
            is_admin_val = request.form.get('is_admin', 'false').lower() == 'true'
            if not person_id:
                error = 'Person ID is required.'
            else:
                person = Person.query.get(int(person_id))
                if not person:
                    error = 'Person not found.'
                else:
                    person.is_admin = is_admin_val
                    db.session.commit()
                    role = 'adult' if is_admin_val else 'child'
                    log_activity('settings_updated', f"{person.name} set as {role}", user_name=person.name)
                    success = f'{person.name} is now a {role} account.'

    # Load bonus points settings
    bonus_mode = AppSetting.get('bonus_mode', 'static')
    bonus_static = AppSetting.get('bonus_static', '10')
    bonus_min = AppSetting.get('bonus_min', '2')
    bonus_max = AppSetting.get('bonus_max', '8')
    bonus_once_per_day = AppSetting.get('bonus_once_per_day', 'true').lower() == 'true'
    quiz_questions_enabled = AppSetting.get('quiz_questions_enabled', 'true').lower() == 'true'
    timezone = AppSetting.get('timezone', 'UTC')
    gotify_url = AppSetting.get('gotify_url', '')
    gotify_token = AppSetting.get('gotify_token', '')
    gotify_notify_chores_completed = AppSetting.get('gotify_notify_chores_completed', 'false') == 'true'
    gotify_notify_due_chores_expired = AppSetting.get('gotify_notify_due_chores_expired', 'false') == 'true'
    gotify_notify_people = AppSetting.get('gotify_notify_people', '')
    gotify_notify_people = gotify_notify_people.split(',') if gotify_notify_people else []
    gotify_notify_rewards_added = AppSetting.get('gotify_notify_rewards_added', 'false') == 'true'
    gotify_notify_rewards_redeemed = AppSetting.get('gotify_notify_rewards_redeemed', 'false') == 'true'
    google_calendar_feature_enabled = is_google_calendar_feature_enabled()
    google_calendar_enabled = AppSetting.get('google_calendar_enabled', 'false') == 'true'
    google_calendar_api_key = AppSetting.get('google_calendar_api_key', '')
    google_calendar_id = AppSetting.get('google_calendar_id', '')
    google_calendar_color_rules = AppSetting.get('google_calendar_color_rules', '')
    google_calendar_max_results = _safe_int(AppSetting.get('google_calendar_max_results', '8'), 8, 1, 100)
    google_calendar_days_ahead = _safe_int(AppSetting.get('google_calendar_days_ahead', '14'), 14, 1, 60)
    google_calendar_refresh_minutes = _safe_int(AppSetting.get('google_calendar_refresh_minutes', '10'), 10, 1, 60)
    gcal_sa_email, _ = _get_gcal_service_account_info() if google_calendar_feature_enabled else (None, None)

    all_chores = Chore.query.filter_by(deleted=False).all()
    family = Person.query.all()
    daily_chores = [c for c in all_chores if c.is_daily]

    # Handle ages
    person_ages = load_person_ages()
    if request.method == 'POST' and 'save_ages' in request.form:
        ages = load_person_ages()  # Start with existing ages to preserve them
        for person in family:
            age_val = request.form.get(f'person_age_{person.id}')
            if age_val and age_val.strip():  # If there's a value, save it
                try:
                    ages[str(person.id)] = int(age_val)
                except ValueError:
                    pass  # Skip invalid age values
            elif age_val == '':  # If explicitly cleared (empty string), remove it
                ages.pop(str(person.id), None)  # Remove from dict if exists
        save_person_ages(ages)
        person_ages = load_person_ages()  # Reload from file to ensure consistency
        success = "Ages saved successfully!"
    master_pin = AppSetting.get('master_pin')
    return render_template(
        'settings.html',
        daily_chores=daily_chores,
        all_chores=all_chores,
        master_pin_set=bool(master_pin),
        bonus_mode=bonus_mode,
        bonus_static=bonus_static,
        bonus_min=bonus_min,
        bonus_max=bonus_max,
        bonus_once_per_day=bonus_once_per_day,
        quiz_questions_enabled=quiz_questions_enabled,
        timezone=timezone,
        family=family,
        gotify_url=gotify_url,
        gotify_token=gotify_token,
        gotify_notify_chores_completed=gotify_notify_chores_completed,
        gotify_notify_due_chores_expired=gotify_notify_due_chores_expired,
        gotify_notify_people=gotify_notify_people,
        gotify_notify_rewards_added=gotify_notify_rewards_added,
        gotify_notify_rewards_redeemed=gotify_notify_rewards_redeemed,
        google_calendar_feature_enabled=google_calendar_feature_enabled,
        google_calendar_enabled=google_calendar_enabled,
        google_calendar_api_key=google_calendar_api_key,
        google_calendar_id=google_calendar_id,
        google_calendar_color_rules=google_calendar_color_rules,
        google_calendar_max_results=google_calendar_max_results,
        google_calendar_days_ahead=google_calendar_days_ahead,
        google_calendar_refresh_minutes=google_calendar_refresh_minutes,
        gcal_sa_email=gcal_sa_email,
        error=error,
        success=success,
        person_ages=person_ages,
        reward_system=AppSetting.get_reward_system(),
        tech_minutes_by_person=tech_time_balances([person.id for person in family]),
    )


@routes_bp.route('/settings/gcal-service-account/upload', methods=['POST'])
def gcal_sa_upload():
    _guard = _adult_required()
    if _guard:
        return _guard
    if not is_google_calendar_feature_enabled():
        return jsonify({'success': False, 'error': 'Feature not enabled'}), 403
    if 'gcal_sa_file' not in request.files:
        return jsonify({'success': False, 'error': 'No file received'}), 400
    f = request.files['gcal_sa_file']
    if not f.filename.lower().endswith('.json'):
        return jsonify({'success': False, 'error': 'File must be a .json file'}), 400
    try:
        data = _json.load(f)
    except Exception:
        return jsonify({'success': False, 'error': 'Invalid JSON file'}), 400
    if data.get('type') != 'service_account':
        return jsonify({'success': False, 'error': 'Not a service account key. Download it from Google Cloud Console → IAM → Service Accounts → Keys → Add Key → JSON.'}), 400
    client_email = data.get('client_email', '')
    if not client_email:
        return jsonify({'success': False, 'error': 'client_email missing from key file'}), 400
    sa_path = os.path.join(current_app.instance_path, 'gcal_service_account.json')
    os.makedirs(current_app.instance_path, exist_ok=True)
    with open(sa_path, 'w') as out:
        _json.dump(data, out)
    log_activity('settings_updated', 'Google Calendar service account key uploaded')
    return jsonify({'success': True, 'email': client_email})


@routes_bp.route('/settings/gcal-service-account/delete', methods=['POST'])
def gcal_sa_delete():
    _guard = _adult_required()
    if _guard:
        return _guard
    if not is_google_calendar_feature_enabled():
        return jsonify({'success': False, 'error': 'Feature not enabled'}), 403
    sa_path = os.path.join(current_app.instance_path, 'gcal_service_account.json')
    if os.path.exists(sa_path):
        os.remove(sa_path)
        log_activity('settings_updated', 'Google Calendar service account key removed')
    return jsonify({'success': True})


# Sound effects.
# Built-in clips live in static/sounds and are part of the image, so a rebuild
# replaces that folder. Uploaded clips live in static/uploads/sounds, which is
# the Docker volume that also keeps photos. Hiding a built-in clip is recorded
# in the instance folder so the hide survives a rebuild too.
SOUND_EXTENSIONS = ('.mp3', '.wav', '.ogg')
HIDDEN_SOUNDS_FILENAME = 'hidden_sounds.json'


def _bundled_sounds_dir():
    return os.path.join(current_app.root_path, 'static', 'sounds')


def _custom_sounds_dir():
    folder = os.path.join(
        current_app.root_path,
        current_app.config.get('UPLOAD_FOLDER', UPLOAD_FOLDER),
        'sounds',
    )
    os.makedirs(folder, exist_ok=True)
    return folder


def _hidden_sounds_path():
    return os.path.join(current_app.instance_path, HIDDEN_SOUNDS_FILENAME)


def _load_hidden_sounds():
    path = _hidden_sounds_path()
    if not os.path.exists(path):
        return set()
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = _json.load(f)
        if isinstance(data, list):
            return {os.path.basename(str(name)) for name in data if name}
    except Exception:
        pass
    return set()


def _save_hidden_sounds(names):
    path = _hidden_sounds_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        _json.dump(sorted(names), f)


def _safe_sound_filename(filename):
    """Basename only, so a delete request cannot escape the sounds folders."""
    if not isinstance(filename, str):
        return None
    name = os.path.basename(filename.strip().replace('\\', '/'))
    if not name or name in ('.', '..'):
        return None
    if filename_has_executable_extension(name) or not name.lower().endswith(SOUND_EXTENSIONS):
        return None
    return name


def _sound_url(folder_url, name):
    return folder_url + quote(name)


def _iter_sound_files(folder):
    if not os.path.isdir(folder):
        return []
    names = []
    for name in os.listdir(folder):
        if filename_has_executable_extension(name) or not name.lower().endswith(SOUND_EXTENSIONS):
            continue
        if os.path.isfile(os.path.join(folder, name)):
            names.append(name)
    return names


def _list_sound_entries():
    """Bundled clips plus uploads. An upload with the same name wins."""
    hidden = _load_hidden_sounds()
    entries = {}
    for name in _iter_sound_files(_bundled_sounds_dir()):
        if name in hidden:
            continue
        entries[name] = {
            'name': name,
            'url': _sound_url('/static/sounds/', name),
            'custom': False,
        }
    for name in _iter_sound_files(_custom_sounds_dir()):
        entries[name] = {
            'name': name,
            'url': _sound_url('/static/uploads/sounds/', name),
            'custom': True,
        }
    return [entries[name] for name in sorted(entries, key=str.lower)]


@routes_bp.route('/api/sounds', methods=['GET'])
def list_sounds():
    try:
        return jsonify({'success': True, 'sounds': _list_sound_entries()})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@routes_bp.route('/api/sounds/upload', methods=['POST'])
def upload_sound():
    _guard = _adult_required()
    if _guard:
        return _guard
    if 'sound_file' not in request.files:
        return jsonify({'success': False, 'error': 'No file part'}), 400
    file = request.files['sound_file']
    if file.filename == '':
        return jsonify({'success': False, 'error': 'No selected file'}), 400
    if filename_has_executable_extension(file.filename) or not file.filename.lower().endswith(SOUND_EXTENSIONS):
        return jsonify({'success': False, 'error': 'Unsupported file type'}), 400
    filename = secure_filename(file.filename)
    if (
        not filename
        or filename_has_executable_extension(filename)
        or not filename.lower().endswith(SOUND_EXTENSIONS)
    ):
        return jsonify({'success': False, 'error': 'Unsupported file type'}), 400
    filepath = os.path.join(_custom_sounds_dir(), filename)
    file.save(filepath)
    hidden = _load_hidden_sounds()
    if filename in hidden:
        hidden.remove(filename)
        _save_hidden_sounds(hidden)
    return jsonify({
        'success': True,
        'filename': filename,
        'url': _sound_url('/static/uploads/sounds/', filename),
    })


@routes_bp.route('/api/sounds/delete', methods=['POST'])
def delete_sound():
    _guard = _adult_required()
    if _guard:
        return _guard
    data = request.get_json(silent=True) or {}
    filename = _safe_sound_filename(data.get('filename'))
    if not filename:
        return jsonify({'success': False, 'error': 'Filename required'}), 400
    try:
        removed = False
        custom_path = os.path.join(_custom_sounds_dir(), filename)
        if os.path.isfile(custom_path):
            os.remove(custom_path)
            removed = True
        bundled_path = os.path.join(_bundled_sounds_dir(), filename)
        if os.path.isfile(bundled_path):
            # Leave the image copy in place. A rebuild would restore a deleted
            # file, and a bind-mounted source tree would lose a tracked clip.
            hidden = _load_hidden_sounds()
            hidden.add(filename)
            _save_hidden_sounds(hidden)
            removed = True
        if not removed:
            return jsonify({'success': False, 'error': 'File not found'}), 404
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@routes_bp.route('/add_daily_chore', methods=['POST'])
def add_daily_chore():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        if request.is_json:
            data = request.get_json()
            title = data.get('title')
            assigned_to = data.get('assigned_to')
            points = float(data.get('points', 1))
        else:
            title = request.form.get('title')
            assigned_to = request.form.get('assigned_to')
            points = float(request.form.get('points', 1))
        if not title or not assigned_to:
            return jsonify({
                'success': False,
                'error': "Title and Assigned To are required fields."
            }), 400
        # Default to the family's today for daily chores
        due_date = _family_today()
        # Look up the person by name to get their ID
        person = Person.query.filter_by(name=assigned_to).first()
        assigned_to_id = person.id if person else None
        new_chore = Chore(
            title=title,
            assigned_to=assigned_to,
            assigned_to_id=assigned_to_id,
            points=points,
            completed=False,
            date_completed=None,
            is_daily=True,
            due_date=due_date
        )
        db.session.add(new_chore)
        db.session.commit()
        # Log the activity
        log_activity(
            'daily_chore_added',
            f"Daily chore '{title}' worth {points} points was added for {assigned_to}",
            user_name=assigned_to
        )
        completed, total = Chore.calculate_weekly_progress(assigned_to)
        return jsonify({
            'success': True,
            'chore_id': new_chore.id,
            'progress': {
                'completed': completed,
                'total': total
            }
        })
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error adding daily chore: {str(e)}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 400

# --- EDIT DAILY CHORE ROUTE ---
@routes_bp.route('/edit_daily_chore', methods=['POST'])
def edit_daily_chore():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        if not request.is_json:
            return jsonify({'success': False, 'error': 'JSON required'}), 400
        data = request.get_json()
        chore_id = data.get('chore_id')
        title = data.get('title')
        assigned_to = data.get('assigned_to')
        points = float(data.get('points', 1))
        days_of_week = data.get('days_of_week', [])
        if not chore_id or not title or not assigned_to:
            return jsonify({'success': False, 'error': 'Missing required fields'}), 400
        chore = Chore.query.get(chore_id)
        if not chore or not chore.is_daily:
            return jsonify({'success': False, 'error': 'Daily chore not found'}), 404
        chore.title = title
        chore.assigned_to = assigned_to
        # Update assigned_to_id based on assigned_to name
        person = Person.query.filter_by(name=assigned_to).first()
        chore.assigned_to_id = person.id if person else None
        chore.points = points
        # Normalize days_of_week to lowercase and trimmed before saving
        if days_of_week:
            days_of_week = [d.strip().lower() for d in days_of_week]
            chore.days_of_week = ','.join(days_of_week)
            chore.is_daily = True  # Force is_daily True if days_of_week is set
        else:
            chore.days_of_week = None
        db.session.commit()
        log_activity('daily_chore_edited', f"Daily chore '{title}' was edited for {assigned_to}", user_name=assigned_to)
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error editing daily chore: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 400

# --- DELETE DAILY CHORE ROUTE ---
@routes_bp.route('/delete_daily_chore', methods=['POST'])
def delete_daily_chore():
    """
    Delete a daily chore permanently by marking it as deleted.
    This is a specialized endpoint for daily chores only.
    """
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        # Get request data
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': 'No JSON data provided'}), 400
            
        chore_id = data.get('chore_id')
        
        print(f"[delete_daily_chore] Received data: chore_id={chore_id}")
        
        # Validate chore_id
        if not chore_id:
            return jsonify({'success': False, 'error': 'Chore ID is required'}), 400
            
        # Find the chore
        chore = Chore.query.get(chore_id)
        if not chore:
            return jsonify({'success': False, 'error': 'Chore not found'}), 404
            
        # Verify it's a daily chore
        if not chore.is_daily:
            return jsonify({'success': False, 'error': 'This endpoint is only for daily chores'}), 400
        
        # Store chore details for logging
        chore_title = chore.title
        chore_assigned_to = chore.assigned_to
        
        print(f"[delete_daily_chore] Processing daily chore: '{chore_title}' (ID: {chore_id})")
        
        # Mark daily chore as deleted
        chore.deleted = True
        db.session.commit()
        
        # Log the activity
        log_activity(
            'daily_chore_deleted', 
            f"Daily chore '{chore_title}' was permanently deleted for {chore_assigned_to}", 
            user_name=chore_assigned_to
        )
        
        message = f"Daily chore '{chore_title}' has been permanently deleted"
        print(f"[delete_daily_chore] Success: {message}")
        
        return jsonify({
            'success': True,
            'message': message,
            'chore_id': chore_id
        })
        
    except Exception as e:
        db.session.rollback()
        error_msg = f"Error deleting daily chore: {str(e)}"
        print(f"[delete_daily_chore] Exception: {error_msg}")
        log_activity('system_error', error_msg)
        return jsonify({'success': False, 'error': error_msg}), 500

@routes_bp.route('/delete_chore', methods=['POST'])
def delete_chore():
    """
    Delete a chore (daily or non-daily).
    For daily chores: permanent=True marks as deleted, permanent=False skips for today only.
    For non-daily chores: always permanently deleted from database.
    """
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        # Get request data
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': 'No JSON data provided'}), 400
            
        chore_id = data.get('chore_id')
        permanent = data.get('permanent', False)

        # Validate chore_id
        if not chore_id:
            return jsonify({'success': False, 'error': 'Chore ID is required'}), 400

        # Find the chore
        chore = Chore.query.get(chore_id)
        if not chore:
            return jsonify({'success': False, 'error': 'Chore not found'}), 404
        
        # Store chore details for logging
        chore_title = chore.title
        chore_assigned_to = chore.assigned_to
        is_daily = chore.is_daily
        
        # Handle deletion based on chore type
        if is_daily:
            if permanent:
                chore.deleted = True
                db.session.commit()
                log_activity(
                    'daily_chore_deleted',
                    f"Daily chore '{chore_title}' was permanently deleted for {chore_assigned_to}",
                    user_name=chore_assigned_to
                )
                message = f"Daily chore '{chore_title}' has been permanently deleted"
            else:
                # Hide it for the rest of today. Tomorrow's board includes a
                # daily chore whose due date is that day.
                chore.due_date = _family_today() + timedelta(days=1)
                # The morning reset only reopens a repeating chore once its
                # due date is already past. A finished chore left completed
                # would stay hidden tomorrow as well. Reopen it without
                # taking back the points already awarded for today.
                if chore.completed:
                    chore.completed = False
                db.session.commit()
                log_activity(
                    'daily_chore_skipped',
                    f"Daily chore '{chore_title}' was skipped/deleted for today for {chore_assigned_to}",
                    user_name=chore_assigned_to
                )
                message = f"Daily chore '{chore_title}' has been skipped for today"
        else:
            db.session.delete(chore)
            db.session.commit()
            log_activity(
                'chore_deleted',
                f"Chore '{chore_title}' was permanently deleted for {chore_assigned_to}",
                user_name=chore_assigned_to
            )
            message = f"Chore '{chore_title}' has been permanently deleted"

        return jsonify({
            'success': True, 
            'message': message,
            'chore_id': chore_id
        })
        
    except Exception as e:
        db.session.rollback()
        error_msg = f"Error deleting chore: {str(e)}"
        log_activity('system_error', error_msg)
        return jsonify({'success': False, 'error': error_msg}), 500

@routes_bp.route('/get_chores', methods=['GET'])
def get_chores():
    try:
        # --- Gotify notification for reward added ---
        gotify_notify_rewards_added = AppSetting.get('gotify_notify_rewards_added', 'false') == 'true'
        gotify_url = AppSetting.get('gotify_url', '')
        gotify_token = AppSetting.get('gotify_token', '')
        if gotify_notify_rewards_added and gotify_url and gotify_token:
            try:
                msg = f"Reward '{title}' worth {points_required} points was added for {assigned_to}."
                requests.post(
                    f"{gotify_url.rstrip('/')}/message?token={gotify_token}",
                    json={
                        "title": "Reward Added",
                        "message": msg,
                        "priority": 4
                    },
                    timeout=5
                )
            except Exception as e:
                print(f"[Gotify] Error sending reward added notification: {e}")

        return redirect(url_for('routes.index'))
    except Exception as e:
        db.session.rollback()
        error_msg = f"Error deleting reward: {str(e)}"
        print(f"[delete_reward] Exception: {error_msg}")
        log_activity('system_error', error_msg)
        return jsonify({'success': False, 'error': error_msg}), 500

@routes_bp.route('/save_column_color', methods=['POST'])
def save_column_color():
    try:
        data = request.get_json()
        person_id = data.get('person_id')
        color = data.get('color')
        
        person = Person.query.get(person_id)
        if not person:
            return jsonify({
                'success': False,
                'error': 'Person not found'
            }), 404
        
        person.color = color
        db.session.commit()
        
        # Log the activity
        log_activity(
            'color_updated',
            f"Column color was changed to {color} for {person.name}",
            user_name=person.name
        )
        
        return jsonify({'success': True})
        
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error updating color: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 400

@routes_bp.route('/get_column_color/<int:person_id>', methods=['GET'])
def get_column_color(person_id):
    try:
        person = Person.query.get(person_id)
        if not person:
            return jsonify({
                'success': False,
                'error': 'Person not found'
            }), 404
        
        return jsonify({
            'success': True,
            'color': person.color
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 400

@routes_bp.route('/update_order', methods=['POST'])
def update_order():
    try:
        data = request.get_json()
        person_id = data.get('person_id')
        new_order = int(data.get('order'))
        
        person = Person.query.get(person_id)
        if not person:
            return jsonify({'success': False, 'error': 'Person not found'}), 404
            
        person.order = new_order
        db.session.commit()
        
        # Log the activity
        log_activity(
            'order_updated',
            f"Column order was updated to position {new_order} for {person.name}",
            user_name=person.name
        )
        
        return jsonify({
            'success': True, 
            'message': f"Order updated to {new_order} for {person.name}"
        })
        
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error updating order: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 400

@routes_bp.route('/update_name', methods=['POST'])
def update_name():
    try:
        data = request.get_json()
        person_id = data.get('person_id')
        new_name = data.get('new_name', '').strip()
        
        if not new_name:
            return jsonify({'success': False, 'error': 'New name cannot be empty'}), 400
        
        person = Person.query.get(person_id)
        if not person:
            return jsonify({'success': False, 'error': 'Person not found'}), 404

        taken = Person.query.filter(Person.id != person.id, Person.name == new_name).first()
        if taken:
            return jsonify({'success': False, 'error': 'That name is already used by someone else'}), 400

        old_name = person.name
        person.name = new_name
        # Chores and rewards store the name as well as the person id. Leaving
        # the copy stale makes completion look up nobody and roll back, and
        # makes reward redemption read the points column for a name that no
        # longer exists.
        if old_name != new_name:
            Chore.query.filter(
                (Chore.assigned_to_id == person.id) | (Chore.assigned_to == old_name)
            ).update({Chore.assigned_to: new_name}, synchronize_session=False)
            Reward.query.filter(
                (Reward.assigned_to_id == person.id) | (Reward.assigned_to == old_name)
            ).update({Reward.assigned_to: new_name}, synchronize_session=False)
        db.session.commit()

        # Log the activity
        log_activity(
            'name_updated',
            f"Name was changed from '{old_name}' to '{new_name}'",
            user_name=new_name
        )

        return jsonify({
            'success': True,
            'message': f'Name updated successfully',
            'new_name': new_name
        })

    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error updating name: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 400


# ── Organise API ──────────────────────────────────────────────────────────────

def _optional_int(raw):
    if raw in (None, ''):
        return None
    return int(raw)


def _optional_date(raw):
    value = str(raw or '').strip()
    if not value:
        return None
    from datetime import date as _date
    return _date.fromisoformat(value)


def _bump_vehicle_odometer(item, mileage):
    if mileage is None:
        return
    if item.current_odometer is None or mileage > item.current_odometer:
        item.current_odometer = mileage


def _apply_vehicle_next_service(item, next_date, next_mileage, overwrite=False):
    if next_date is not None or overwrite:
        item.next_service_date = next_date
    if next_mileage is not None or overwrite:
        item.next_service_mileage = next_mileage


def _service_is_latest(item_id, service_date, service_id):
    """True when no other log for this car is newer than this one."""
    from models import VehicleService
    rows = VehicleService.query.filter(
        VehicleService.organise_item_id == item_id,
        VehicleService.id != service_id,
    ).all()
    if service_date is None:
        return not any(row.service_date is not None for row in rows)
    for row in rows:
        if row.service_date is None:
            continue
        if row.service_date > service_date:
            return False
        if row.service_date == service_date and row.id > service_id:
            return False
    return True


def _organise_parent_id(raw, exclude_id=None):
    """Validate a linked-car parent id. Returns int or None."""
    if raw in (None, '', 0, '0'):
        return None
    from models import OrganiseItem
    try:
        parent_id = int(raw)
    except (TypeError, ValueError):
        raise ValueError('Invalid linked car')
    if exclude_id and parent_id == exclude_id:
        raise ValueError('A car cannot be linked to itself')
    parent = OrganiseItem.query.get(parent_id)
    if not parent:
        raise ValueError('Linked car not found')
    if parent.parent_id:
        raise ValueError('Can only link to a car, not another document')
    if parent.category != 'Car':
        raise ValueError('Linked item must be a car')
    return parent_id


def _is_vehicle_record(item):
    if not item or item.parent_id or item.category != 'Car':
        return False
    if item.vehicle_make or item.vehicle_model or item.vehicle_year or item.vehicle_rego:
        return True
    known = {
        'Registration / Rego', 'CTP / Green Slip', 'Comprehensive Insurance',
        'Roadworthy Certificate', 'Road Tax', 'Roadside Assistance',
        'E-Tag / Toll Account', 'Warranty', 'Car Loan', 'Parking Permit',
    }
    return (item.title or '').strip() not in known


def _organise_scope_label(item):
    if not item:
        return ''
    parts = [str(p) for p in (item.vehicle_year, item.vehicle_make, item.vehicle_model) if p]
    name = ' '.join(parts) if parts else (item.title or '')
    if item.vehicle_rego:
        return f'{name} · {item.vehicle_rego}'
    return name


def _file_organise_archive(item, paid_on, cost, covered_until, next_due):
    """Keep a paid period. The live document can stay for the next renewal."""
    from models import OrganiseItem, OrganiseArchive
    parent = OrganiseItem.query.get(item.parent_id) if item.parent_id else None
    if parent:
        scope = _organise_scope_label(parent)
    elif item.category == 'Car' and not item.parent_id:
        scope = _organise_scope_label(item) or item.category or ''
    else:
        scope = item.category or ''
    row = OrganiseArchive(
        organise_item_id=item.id,
        title=(item.title or 'Document')[:200],
        car_label=(scope[:200] or None),
        provider=item.provider,
        icon=item.icon,
        cost=cost,
        covered_until=covered_until,
        paid_on=paid_on or date.today(),
        next_due=next_due,
    )
    db.session.add(row)
    return row


def _archive_rows():
    from models import OrganiseArchive
    rows = OrganiseArchive.query.order_by(
        OrganiseArchive.paid_on.desc(),
        OrganiseArchive.id.desc(),
    ).all()
    return [row.to_dict() for row in rows]


def _organise_lists():
    """Active rows, plus full items that were archived and can be restored."""
    from models import OrganiseItem
    rows = OrganiseItem.query.order_by(
        OrganiseItem.category, OrganiseItem.sort_order, OrganiseItem.id,
    ).all()
    active = [item.to_dict() for item in rows if not item.archived]
    archived_items = [item.to_dict() for item in rows if item.archived]
    return active, archived_items


def _mark_organise_archived(item):
    """Hide an item and, for a car, the documents on it. Rows are kept."""
    from models import OrganiseItem
    item.archived = True
    if not item.parent_id:
        for child in OrganiseItem.query.filter_by(parent_id=item.id).all():
            child.archived = True


def _restore_organise_item(item):
    """Put an archived item back. Restoring a document also shows its car."""
    from models import OrganiseItem
    item.archived = False
    if item.parent_id:
        parent = OrganiseItem.query.get(item.parent_id)
        if parent and parent.archived:
            parent.archived = False
    else:
        for child in OrganiseItem.query.filter_by(parent_id=item.id).all():
            child.archived = False


@routes_bp.route('/api/organise', methods=['GET'])
def api_organise_list():
    active, archived_items = _organise_lists()
    return jsonify({
        'success': True,
        'items': active,
        'archived_items': archived_items,
        'archive': _archive_rows(),
    })


@routes_bp.route('/api/organise', methods=['POST'])
def api_organise_create():
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import OrganiseItem
    try:
        data = request.get_json() or {}
        title = str(data.get('title', '')).strip()[:200]
        if not title:
            return jsonify({'success': False, 'error': 'Title is required'}), 400
        category = str(data.get('category', 'General')).strip()[:80] or 'General'
        provider = str(data.get('provider', '')).strip()[:200] or None
        notes = str(data.get('notes', '')).strip()[:2000] or None
        icon = str(data.get('icon', '')).strip()[:10] or None
        paid = bool(data.get('paid', False))
        cost_raw = data.get('cost')
        cost = float(cost_raw) if cost_raw not in (None, '') else None
        reminder_days = int(data.get('reminder_days', 30))
        reminder_days = max(1, min(365, reminder_days))
        due_date_str = str(data.get('due_date', '') or '')
        last_date_str = str(data.get('last_date', '') or '')
        due_date = None
        last_date = None
        if due_date_str:
            from datetime import date as _date
            due_date = _date.fromisoformat(due_date_str)
        if last_date_str:
            from datetime import date as _date
            last_date = _date.fromisoformat(last_date_str)
        vehicle_make = str(data.get('vehicle_make', '') or '').strip()[:100] or None
        vehicle_model = str(data.get('vehicle_model', '') or '').strip()[:100] or None
        vehicle_year_raw = data.get('vehicle_year')
        vehicle_year = int(vehicle_year_raw) if vehicle_year_raw not in (None, '') else None
        vehicle_rego = str(data.get('vehicle_rego', '') or '').strip()[:20] or None
        current_odometer = _optional_int(data.get('current_odometer'))
        next_service_date = _optional_date(data.get('next_service_date'))
        next_service_mileage = _optional_int(data.get('next_service_mileage'))
        parent_id = _organise_parent_id(data.get('parent_id'))
        if parent_id:
            vehicle_make = vehicle_model = vehicle_year = vehicle_rego = None
            current_odometer = next_service_date = next_service_mileage = None
        item = OrganiseItem(
            category=category, title=title, provider=provider, notes=notes,
            due_date=due_date, last_date=last_date, paid=paid, cost=cost,
            reminder_days=reminder_days, icon=icon,
            vehicle_make=vehicle_make, vehicle_model=vehicle_model,
            vehicle_year=vehicle_year, vehicle_rego=vehicle_rego,
            current_odometer=current_odometer,
            next_service_date=next_service_date,
            next_service_mileage=next_service_mileage,
            parent_id=parent_id,
        )
        db.session.add(item)
        db.session.commit()
        log_activity('organise_added', f"Organise item '{title}' added in category '{category}'")
        return jsonify({'success': True, 'item': item.to_dict()})
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/organise/<int:item_id>', methods=['PUT'])
def api_organise_update(item_id):
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import OrganiseItem
    try:
        item = OrganiseItem.query.get(item_id)
        if not item:
            return jsonify({'success': False, 'error': 'Item not found'}), 404
        data = request.get_json() or {}
        if data.get('archive_payment'):
            if 'cost' in data and data['cost'] not in (None, ''):
                paid_cost = float(data['cost'])
            elif 'cost' in data:
                paid_cost = None
            else:
                paid_cost = item.cost
            _file_organise_archive(
                item,
                paid_on=_optional_date(data.get('last_date')) or date.today(),
                cost=paid_cost,
                covered_until=item.due_date,
                next_due=_optional_date(data.get('due_date')) if data.get('due_date') else None,
            )
        if 'title' in data:
            item.title = str(data['title']).strip()[:200]
            if not item.title:
                return jsonify({'success': False, 'error': 'Title cannot be empty'}), 400
        if 'category' in data:
            item.category = str(data['category']).strip()[:80] or 'General'
        if 'provider' in data:
            item.provider = str(data['provider']).strip()[:200] or None
        if 'notes' in data:
            item.notes = str(data['notes']).strip()[:2000] or None
        if 'icon' in data:
            item.icon = str(data['icon']).strip()[:10] or None
        if 'paid' in data:
            item.paid = bool(data['paid'])
        if 'cost' in data:
            item.cost = float(data['cost']) if data['cost'] not in (None, '') else None
        if 'reminder_days' in data:
            item.reminder_days = max(1, min(365, int(data['reminder_days'])))
        if 'due_date' in data:
            due_date_str = str(data['due_date'] or '').strip()
            from datetime import date as _date
            item.due_date = _date.fromisoformat(due_date_str) if due_date_str else None
        if 'last_date' in data:
            last_date_str = str(data['last_date'] or '').strip()
            from datetime import date as _date
            item.last_date = _date.fromisoformat(last_date_str) if last_date_str else None
        if 'vehicle_make' in data:
            item.vehicle_make = str(data['vehicle_make'] or '').strip()[:100] or None
        if 'vehicle_model' in data:
            item.vehicle_model = str(data['vehicle_model'] or '').strip()[:100] or None
        if 'vehicle_year' in data:
            item.vehicle_year = int(data['vehicle_year']) if data['vehicle_year'] not in (None, '') else None
        if 'vehicle_rego' in data:
            item.vehicle_rego = str(data['vehicle_rego'] or '').strip()[:20] or None
        if 'current_odometer' in data:
            item.current_odometer = _optional_int(data.get('current_odometer'))
        if 'next_service_date' in data or 'next_service_mileage' in data:
            # The next-service widget sends these keys even when the boxes are
            # cleared. That save is the plan, including "no next service".
            if 'next_service_date' in data:
                item.next_service_date = _optional_date(data.get('next_service_date'))
            if 'next_service_mileage' in data:
                item.next_service_mileage = _optional_int(data.get('next_service_mileage'))
            item.next_service_explicit = True
        if 'parent_id' in data:
            parent_id = _organise_parent_id(data.get('parent_id'), exclude_id=item.id)
            item.parent_id = parent_id
            if parent_id:
                item.vehicle_make = item.vehicle_model = None
                item.vehicle_year = item.vehicle_rego = None
                item.current_odometer = item.next_service_date = item.next_service_mileage = None
        db.session.commit()
        log_activity('organise_updated', f"Organise item '{item.title}' updated")
        return jsonify({'success': True, 'item': item.to_dict()})
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/organise/<int:item_id>/photo', methods=['POST'])
def api_organise_upload_photo(item_id):
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import OrganiseItem
    import os, uuid as _uuid
    item = OrganiseItem.query.get(item_id)
    if not item:
        return jsonify({'success': False, 'error': 'Item not found'}), 404
    if 'photo' not in request.files:
        return jsonify({'success': False, 'error': 'No file provided'}), 400
    file = request.files['photo']
    if not file or file.filename == '':
        return jsonify({'success': False, 'error': 'No file selected'}), 400
    ext = safe_stored_extension(file.filename, {'jpg', 'jpeg', 'png', 'webp'})
    if not ext:
        return jsonify({'success': False, 'error': 'Invalid file type (jpg/png/webp only)'}), 400
    file.seek(0, 2)
    size = file.tell()
    file.seek(0)
    if size > 5 * 1024 * 1024:
        return jsonify({'success': False, 'error': 'File too large (max 5 MB)'}), 400
    upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'organise')
    os.makedirs(upload_dir, exist_ok=True)
    if item.photo_filename:
        old_path = os.path.join(upload_dir, item.photo_filename)
        if os.path.exists(old_path):
            os.remove(old_path)
    filename = f"{item_id}_{_uuid.uuid4().hex[:8]}{ext}"
    file.save(os.path.join(upload_dir, filename))
    item.photo_filename = filename
    db.session.commit()
    return jsonify({'success': True, 'photo_url': f'/static/uploads/organise/{filename}'})


@routes_bp.route('/api/organise/archive/<int:archive_id>', methods=['DELETE'])
def api_organise_archive_delete(archive_id):
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import OrganiseArchive
    row = OrganiseArchive.query.get(archive_id)
    if not row:
        return jsonify({'success': False, 'error': 'Archive entry not found'}), 404
    db.session.delete(row)
    db.session.commit()
    return jsonify({'success': True})


@routes_bp.route('/api/organise/<int:item_id>/archive', methods=['POST'])
def api_organise_move_to_archive(item_id):
    """File a finished document in the archive and take it off the current list."""
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import OrganiseItem
    try:
        item = OrganiseItem.query.get(item_id)
        if not item:
            return jsonify({'success': False, 'error': 'Item not found'}), 404
        if OrganiseItem.query.filter_by(parent_id=item.id).first() or _is_vehicle_record(item):
            return jsonify({
                'success': False,
                'error': 'Archive the documents on this car, not the car itself',
            }), 400
        title = item.title
        _mark_organise_archived(item)
        db.session.commit()
        log_activity('organise_archived', f"Organise item '{title}' moved to the archive")
        _active, archived_items = _organise_lists()
        return jsonify({
            'success': True,
            'archive': _archive_rows(),
            'archived_items': archived_items,
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/organise/<int:item_id>', methods=['DELETE'])
def api_organise_delete(item_id):
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import OrganiseItem
    try:
        item = OrganiseItem.query.get(item_id)
        if not item:
            return jsonify({'success': False, 'error': 'Item not found'}), 404
        title = item.title
        _mark_organise_archived(item)
        db.session.commit()
        log_activity('organise_archived', f"Organise item '{title}' archived")
        return jsonify({'success': True, 'archived': True})
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/organise/<int:item_id>/restore', methods=['POST'])
def api_organise_restore(item_id):
    """Bring an archived car or document back to the default list."""
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import OrganiseItem
    try:
        item = OrganiseItem.query.get(item_id)
        if not item:
            return jsonify({'success': False, 'error': 'Item not found'}), 404
        title = item.title
        _restore_organise_item(item)
        db.session.commit()
        log_activity('organise_restored', f"Organise item '{title}' restored from the archive")
        active, archived_items = _organise_lists()
        return jsonify({
            'success': True,
            'items': active,
            'archived_items': archived_items,
        })
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 400


# ── Vehicle Service History API ───────────────────────────────────────────────

@routes_bp.route('/api/organise/<int:item_id>/services', methods=['GET'])
def api_vehicle_services_list(item_id):
    from models import OrganiseItem, VehicleService
    item = OrganiseItem.query.get(item_id)
    if not item:
        return jsonify({'success': False, 'error': 'Item not found'}), 404
    services = VehicleService.query.filter_by(organise_item_id=item_id)\
        .order_by(VehicleService.service_date.desc(), VehicleService.id.desc()).all()
    return jsonify({'success': True, 'services': [s.to_dict() for s in services]})


@routes_bp.route('/api/organise/<int:item_id>/services', methods=['POST'])
def api_vehicle_services_create(item_id):
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import OrganiseItem, VehicleService
    item = OrganiseItem.query.get(item_id)
    if not item:
        return jsonify({'success': False, 'error': 'Item not found'}), 404
    try:
        data = request.get_json() or {}
        service_type = str(data.get('service_type', '')).strip()[:200]
        if not service_type:
            return jsonify({'success': False, 'error': 'Service type is required'}), 400
        service_date_str = str(data.get('service_date', '') or '').strip()
        service_date = None
        if service_date_str:
            from datetime import date as _date
            service_date = _date.fromisoformat(service_date_str)
        mileage_raw = data.get('mileage')
        mileage = int(mileage_raw) if mileage_raw not in (None, '') else None
        cost_raw = data.get('cost')
        cost = float(cost_raw) if cost_raw not in (None, '') else None
        provider = str(data.get('provider', '') or '').strip()[:200] or None
        notes = str(data.get('notes', '') or '').strip()[:2000] or None
        next_service_date_str = str(data.get('next_service_date', '') or '').strip()
        next_service_date = None
        if next_service_date_str:
            from datetime import date as _date
            next_service_date = _date.fromisoformat(next_service_date_str)
        next_service_mileage_raw = data.get('next_service_mileage')
        next_service_mileage = int(next_service_mileage_raw) if next_service_mileage_raw not in (None, '') else None
        svc = VehicleService(
            organise_item_id=item_id,
            service_type=service_type,
            service_date=service_date,
            mileage=mileage,
            cost=cost,
            provider=provider,
            notes=notes,
            next_service_date=next_service_date,
            next_service_mileage=next_service_mileage,
        )
        db.session.add(svc)
        db.session.flush()
        _bump_vehicle_odometer(item, mileage)
        # A backdated receipt stores the interval that followed that visit.
        # Copying it onto the car would replace a later plan with a past one.
        if (
            (next_service_date is not None or next_service_mileage is not None)
            and _service_is_latest(item_id, service_date, svc.id)
        ):
            _apply_vehicle_next_service(item, next_service_date, next_service_mileage)
        db.session.commit()
        log_activity('vehicle_service_added', f"Service '{service_type}' added to '{item.title}'")
        return jsonify({'success': True, 'service': svc.to_dict()})
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/organise/<int:item_id>/services/<int:service_id>', methods=['PUT'])
def api_vehicle_services_update(item_id, service_id):
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import OrganiseItem, VehicleService
    svc = VehicleService.query.filter_by(id=service_id, organise_item_id=item_id).first()
    if not svc:
        return jsonify({'success': False, 'error': 'Service record not found'}), 404
    try:
        data = request.get_json() or {}
        item = OrganiseItem.query.get(item_id)
        previous_next_date = svc.next_service_date
        previous_next_km = svc.next_service_mileage
        if 'service_type' in data:
            svc.service_type = str(data['service_type']).strip()[:200]
            if not svc.service_type:
                return jsonify({'success': False, 'error': 'Service type cannot be empty'}), 400
        if 'service_date' in data:
            sd = str(data['service_date'] or '').strip()
            from datetime import date as _date
            svc.service_date = _date.fromisoformat(sd) if sd else None
        if 'mileage' in data:
            svc.mileage = int(data['mileage']) if data['mileage'] not in (None, '') else None
        if 'cost' in data:
            svc.cost = float(data['cost']) if data['cost'] not in (None, '') else None
        if 'provider' in data:
            svc.provider = str(data['provider'] or '').strip()[:200] or None
        if 'notes' in data:
            svc.notes = str(data['notes'] or '').strip()[:2000] or None
        if 'next_service_date' in data:
            nsd = str(data['next_service_date'] or '').strip()
            from datetime import date as _date
            svc.next_service_date = _date.fromisoformat(nsd) if nsd else None
        if 'next_service_mileage' in data:
            svc.next_service_mileage = int(data['next_service_mileage']) if data['next_service_mileage'] not in (None, '') else None
        if item:
            _bump_vehicle_odometer(item, svc.mileage)
            # Each log stores the next service that was due after that visit.
            # Saving notes on an older visit, or re-saving the latest visit
            # without changing those fields, must not put that old target
            # back on the car after the plan has been moved.
            next_changed = (
                svc.next_service_date != previous_next_date
                or svc.next_service_mileage != previous_next_km
            )
            if (
                next_changed
                and (svc.next_service_date is not None or svc.next_service_mileage is not None)
                and _service_is_latest(item_id, svc.service_date, svc.id)
            ):
                _apply_vehicle_next_service(item, svc.next_service_date, svc.next_service_mileage)
        db.session.commit()
        log_activity('vehicle_service_updated', f"Service '{svc.service_type}' updated")
        return jsonify({'success': True, 'service': svc.to_dict()})
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 400


@routes_bp.route('/api/organise/<int:item_id>/services/<int:service_id>', methods=['DELETE'])
def api_vehicle_services_delete(item_id, service_id):
    _guard = _adult_required()
    if _guard:
        return _guard
    from models import VehicleService
    svc = VehicleService.query.filter_by(id=service_id, organise_item_id=item_id).first()
    if not svc:
        return jsonify({'success': False, 'error': 'Service record not found'}), 404
    try:
        label = svc.service_type
        db.session.delete(svc)
        db.session.commit()
        log_activity('vehicle_service_deleted', f"Service '{label}' deleted")
        return jsonify({'success': True})
    except Exception as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 400

@routes_bp.route('/reset_points', methods=['POST'])
def reset_points():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        data = request.get_json()
        person_id = data.get('person_id')
        new_points = data.get('new_points')
        
        if new_points is None:
            new_points = 0
        
        person = Person.query.get(person_id)
        if not person:
            return jsonify({'success': False, 'error': 'Person not found'}), 404
        
        # Cash balances use cents. int() turned 2.50 into 2.
        try:
            parsed = Decimal(str(new_points).strip())
        except (InvalidOperation, TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Invalid points value.'}), 400
        if not parsed.is_finite():
            return jsonify({'success': False, 'error': 'Invalid points value.'}), 400
        if parsed < 0:
            return jsonify({'success': False, 'error': 'Points cannot be negative'}), 400
        new_points = _round_points(parsed)

        old_points = _round_points(person.points)
        person.points = new_points
        person.bonus_points = 0
        db.session.commit()
        
        # Log the activity
        log_activity(
            'points_reset',
            f"Points were reset from {old_points} to {new_points} for {person.name} (bonus points also reset)",
            user_name=person.name
        )
        
        return jsonify({
            'success': True,
            'message': f'Points for {person.name} have been set to {person.points} (bonus points reset to 0)',
            'new_points': _round_points(person.points + person.bonus_points)
        })
        
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error resetting points: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 400


def _parse_minute_delta(raw):
    """A whole number of minutes to add or subtract. Zero is rejected by the caller."""
    if isinstance(raw, bool) or raw is None:
        raise ValueError('Enter a whole number of minutes.')
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        if not raw.is_integer():
            raise ValueError('Enter a whole number of minutes.')
        return int(raw)
    text = str(raw).strip()
    if not re.fullmatch(r'-?\d+', text):
        raise ValueError('Enter a whole number of minutes.')
    return int(text)


@routes_bp.route('/adjust_tech_time', methods=['POST'])
def adjust_tech_time():
    """Adult correction of this week's tech-time balance.

    ``minutes`` is a delta: positive adds, negative subtracts. The row is
    stored against the current week, so it expires with that week. Points
    and cash balances are not changed.
    """
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        data = request.get_json(silent=True) or {}
        person = Person.query.get(data.get('person_id'))
        if not person:
            return jsonify({'success': False, 'error': 'Person not found'}), 404
        try:
            delta = _parse_minute_delta(data.get('minutes'))
        except ValueError as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
        if delta == 0:
            return jsonify({'success': False, 'error': 'Enter minutes to add or subtract, other than zero.'}), 400
        if abs(delta) > 100000:
            return jsonify({'success': False, 'error': 'That is too many minutes for one adjustment.'}), 400
        note = str(data.get('note') or '').replace('\n', ' ').replace('\r', ' ').strip()
        if len(note) > 200:
            note = note[:200]
        week_start = current_tech_week_start()
        db.session.add(TechTimeEntry(
            person_id=person.id,
            minutes=delta,
            week_start=week_start,
            source='adjustment',
            note=note or None,
        ))
        db.session.commit()
        balance = tech_time_balance(person.id, week_start)
        verb = 'Added' if delta > 0 else 'Subtracted'
        detail = f"{verb} {abs(delta)} tech time minutes for {person.name}."
        if note:
            detail = f"{detail} Note: {note}."
        detail = f"{detail} Balance is now {format_tech_minutes(balance)}."
        log_activity('tech_time_adjusted', detail, user_name=person.name)
        return jsonify({
            'success': True,
            'tech_minutes': balance,
            'tech_time_display': format_tech_minutes(balance),
            'person_name': person.name,
            'message': detail,
        })
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error adjusting tech time: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 400
    
@routes_bp.route('/complete_reward', methods=['POST'])
def complete_reward():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        data = request.get_json()
        reward_id = data.get('reward_id')

        reward = Reward.query.get(reward_id)
        if not reward:
            return jsonify({'success': False, 'error': 'Reward not found'}), 404

        # The celebration keeps the card on screen for a few seconds and does
        # not reload immediately. A second tap used to charge the cost again.
        if reward.completed:
            return jsonify({'success': False, 'error': 'This reward was already redeemed'}), 409

        # Try multiple approaches to find the person
        person = None

        # Approach 1: Use assigned_to_id from the reward if it exists
        if reward.assigned_to_id:
            person = Person.query.get(reward.assigned_to_id)

        # Approach 2: Use assigned_to name from the reward
        if not person and reward.assigned_to:
            person = Person.query.filter_by(name=reward.assigned_to).first()

        # Approach 3: Use assigned_to_id from the request data
        if not person and data.get('assigned_to_id'):
            person = Person.query.get(data.get('assigned_to_id'))

        # If still no person found, return an error
        if not person:
            error_msg = f"Person not found for reward '{reward.title}'. assigned_to='{reward.assigned_to}', assigned_to_id={reward.assigned_to_id}"
            return jsonify({'success': False, 'error': error_msg}), 404

        available_points = _round_points(person.points)
        required_points = _round_points(reward.points_required)

        if available_points < required_points:
            return jsonify({'success': False, 'error': f'Not enough points to complete this reward. {person.name} has {person.points} points but needs {reward.points_required}'}), 400

        # Claim the reward before taking points. Overlapping taps both pass
        # the check above; only the update that still sees it as open proceeds.
        claimed = Reward.query.filter(
            Reward.id == reward.id,
            Reward.completed.is_(False),
        ).update({Reward.completed: True}, synchronize_session='fetch')
        if not claimed:
            db.session.rollback()
            return jsonify({'success': False, 'error': 'This reward was already redeemed'}), 409

        # Update the reward and person
        person.points = _round_points(person.points - reward.points_required)
        # Apply timezone to reward completion
        from zoneinfo import ZoneInfo
        tz_name = AppSetting.get('timezone', 'UTC')
        app_tz = ZoneInfo(tz_name)
        now_utc = datetime.now(timezone.utc)
        now_local = now_utc.astimezone(app_tz)
        reward.date_completed = now_local.replace(tzinfo=None)

        db.session.commit()
        
        # Log the activity
        log_activity(
            'reward_redeemed',
            f"Reward '{reward.title}' was redeemed for {reward.points_required} points by {person.name}",
            user_name=person.name
        )

        # --- Gotify notification for reward redeemed ---
        gotify_notify_rewards_redeemed = AppSetting.get('gotify_notify_rewards_redeemed', 'false') == 'true'
        gotify_url = AppSetting.get('gotify_url', '')
        gotify_token = AppSetting.get('gotify_token', '')
        if gotify_notify_rewards_redeemed and gotify_url and gotify_token:
            try:
                msg = f"Reward '{reward.title}' was redeemed for {reward.points_required} points by {person.name}."
                requests.post(
                    f"{gotify_url.rstrip('/')}/message?token={gotify_token}",
                    json={
                        "title": "Reward Redeemed",
                        "message": msg,
                        "priority": 4
                    },
                    timeout=5
                )
            except Exception as e:
                print(f"[Gotify] Error sending reward redeemed notification: {e}")

        return jsonify({
            'success': True,
            'message': f'Reward "{reward.title}" has been completed by {person.name}',
            'new_points': _round_points(person.points)
        })
        
    except Exception as e:
        db.session.rollback()
        log_activity('system_error', f"Error completing reward: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 400

@routes_bp.route('/chore_history')
def chore_history():
    # Get all completed chores
    completed_chores = Chore.query.filter(
        Chore.completed == True,
        Chore.deleted == False
    ).order_by(Chore.date_completed.desc()).all()

    # Statistics: Chores completed per person (for pie chart)
    people = Person.query.all()
    chores_by_person = {p.name: 0 for p in people}
    points_by_person = {p.name: 0 for p in people}
    
    for chore in completed_chores:
        person_name = chore.assigned_to
        if person_name in chores_by_person:
            chores_by_person[person_name] += 1
            points_by_person[person_name] += chore.points

    # Statistics: Chores completed per day (last 7 days)
    # Use app timezone for date calculations
    from zoneinfo import ZoneInfo
    tz_name = AppSetting.get('timezone', 'UTC')
    app_tz = ZoneInfo(tz_name)
    now_utc = datetime.now(timezone.utc)
    today = now_utc.astimezone(app_tz).date()
    days = [(today - timedelta(days=i)) for i in range(6, -1, -1)]
    chores_per_day = {d.strftime('%Y-%m-%d'): 0 for d in days}
    
    for chore in completed_chores:
        if chore.date_completed:
            day = chore.date_completed.date().strftime('%Y-%m-%d')
            if day in chores_per_day:
                chores_per_day[day] += 1

    # Format days for display
    formatted_days = [d.strftime('%a %d/%m') for d in days]
    
    # Monthly summary: chores per person for current month
    today_date = date.today()
    first_of_month = today_date.replace(day=1)
    monthly_chores_by_person = defaultdict(int)
    for chore in completed_chores:
        if chore.date_completed and chore.date_completed.date() >= first_of_month:
            if chore.assigned_to:
                monthly_chores_by_person[chore.assigned_to] += 1

    # Top tasks trend: for each person, top 3 tasks and their completion counts over the last 4 weeks
    # Prepare week labels (last 4 weeks)
    trend_weeks = []
    week_starts = []
    for i in range(4, 0, -1):
        week_start = today_date - timedelta(days=today_date.weekday() + 7 * (i - 1))
        week_starts.append(week_start)
        trend_weeks.append(week_start.strftime('%Y-%m-%d'))

    # Gather completions per person per task per week
    person_task_week_counts = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))
    for chore in completed_chores:
        if chore.assigned_to and chore.date_completed:
            for idx, week_start in enumerate(week_starts):
                week_end = week_start + timedelta(days=6)
                if week_start <= chore.date_completed.date() <= week_end:
                    person_task_week_counts[chore.assigned_to][chore.title][idx] += 1

    # For each person, find their top 3 tasks overall (by total completions in 4 weeks)
    top_tasks_trend = {}
    color_palette = [
        '#FF6384', '#36A2EB', '#FFCE56', '#8BC34A', '#FF9800', '#9C27B0', '#607D8B', '#795548'
    ]
    for person, task_counts in person_task_week_counts.items():
        # Sum total completions for each task
        task_totals = {task: sum(counts) for task, counts in task_counts.items()}
        top_tasks = sorted(task_totals.items(), key=lambda x: x[1], reverse=True)[:3]
        trend_list = []
        for idx, (task, _) in enumerate(top_tasks):
            color = color_palette[idx % len(color_palette)]
            trend_list.append({
                'title': task,
                'counts': task_counts[task],
                'color': color
            })
        top_tasks_trend[person] = trend_list
    
    reward_system = AppSetting.get_reward_system()
    return render_template(
        'chore_history.html',
        completed_chores=completed_chores,
        chores_by_person=chores_by_person,
        points_by_person=points_by_person,
        chores_per_day=chores_per_day,
        days=formatted_days,
        day_keys=[d.strftime('%Y-%m-%d') for d in days],
        monthly_chores_by_person=monthly_chores_by_person,
        top_tasks_trend=top_tasks_trend,
        trend_weeks=trend_weeks,
        reward_system=reward_system
    )
    # AppSetting already imported at top
    reward_system = AppSetting.get_reward_system()
    if request.method == 'POST':
        # Handle reward system change
        if 'reward_system' in request.form:
            new_system = request.form.get('reward_system')
            try:
                AppSetting.set_reward_system(new_system)
                reward_system = new_system
            except Exception as e:
                # Optionally flash error
                pass
    # ...existing code...
    return render_template('settings.html',
        # ...existing context...
        reward_system=reward_system,
        # ...existing context...
    )

@routes_bp.route('/edit_reward_image', methods=['POST'])
def edit_reward_image():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        reward_id = request.form.get('reward_id')
        if not reward_id:
            return jsonify({'success': False, 'error': 'Missing reward_id'}), 400
        reward = Reward.query.get(reward_id)
        if not reward:
            return jsonify({'success': False, 'error': 'Reward not found'}), 404
        image_file = request.files.get('image')
        image_url = request.form.get('image_url')
        if image_file and image_file.filename:
            ext = safe_stored_extension(image_file.filename, REWARD_IMAGE_EXTENSIONS)
            if not ext:
                return jsonify({
                    'success': False,
                    'error': 'Invalid image type. Use png, jpg, gif, or webp.',
                }), 400
            filename = f"reward_{uuid.uuid4().hex}{ext}"
            upload_folder = os.path.join(current_app.root_path, current_app.config.get('UPLOAD_FOLDER', UPLOAD_FOLDER))
            os.makedirs(upload_folder, exist_ok=True)
            image_path = os.path.join(upload_folder, filename)
            image_file.save(image_path)
            reward.image_url = url_for('static', filename=f'uploads/{filename}')
        elif image_url:
            reward.image_url = image_url
        else:
            return jsonify({'success': False, 'error': 'No image or URL provided'}), 400
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 400


@routes_bp.route('/edit_reward', methods=['POST'])
def edit_reward():
    _guard = _adult_required()
    if _guard:
        return _guard
    try:
        data = request.get_json() or {}
        reward_id = data.get('reward_id')
        if not reward_id:
            return jsonify({'success': False, 'error': 'Missing reward_id'}), 400
        reward = Reward.query.get(reward_id)
        if not reward:
            return jsonify({'success': False, 'error': 'Reward not found'}), 404

        if 'title' in data and data['title'].strip():
            reward.title = data['title'].strip()
        if 'description' in data:
            reward.description = data['description'].strip()
        if 'points_required' in data:
            try:
                reward.points_required = float(data['points_required'])
            except (ValueError, TypeError):
                return jsonify({'success': False, 'error': 'Invalid points value'}), 400
        if 'assigned_to' in data and data['assigned_to'].strip():
            reward.assigned_to = data['assigned_to'].strip()

        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 400


# Granular edits used by the write API key. The page still saves a whole meal
# week, shopping list, or note board in one POST. A partial body on those
# routes would wipe the rest, so the routes below change one slot, line, or
# card. The full-document saves stay off the write-key allowlist.

def _clean_store_id(raw, default='aldi'):
    store = re.sub(r'[^a-z0-9\-]', '', str(raw or '').strip().lower())[:50]
    return store or default


def _shopping_name_key(name):
    return str(name or '').strip().lower()


def _general_checked_key(name, store):
    return f'general::{store}::{_shopping_name_key(name)}'


def _load_json_setting(key, fallback):
    try:
        data = _json.loads(AppSetting.get(key, ''))
    except Exception:
        data = None
    if isinstance(fallback, dict) and not isinstance(data, dict):
        return {}
    if isinstance(fallback, list) and not isinstance(data, list):
        return []
    return data


def _load_shopping_doc():
    data = _load_json_setting('shopping_list_json', {})
    if not isinstance(data.get('checked'), dict):
        data['checked'] = {}
    if not isinstance(data.get('general'), list):
        data['general'] = []
    for field, empty in (('hidden', {}), ('active', []), ('meal_order', []), ('archived', [])):
        if not isinstance(data.get(field), type(empty)):
            data[field] = empty
    return data


def _save_shopping_doc(data):
    payload = {
        'checked': data.get('checked') or {},
        'general': data.get('general') or [],
        'hidden': data.get('hidden') or {},
        'active': data.get('active') or [],
        'meal_order': data.get('meal_order') or [],
        'archived': data.get('archived') or [],
    }
    AppSetting.set('shopping_list_json', _json.dumps(payload))
    return payload


def _find_general_item(general, name, store):
    wanted = _shopping_name_key(name)
    for item in general:
        if isinstance(item, dict) and _shopping_name_key(item.get('name')) == wanted and item.get('store') == store:
            return item
    return None


@routes_bp.route('/api/shopping_list/items', methods=['POST'])
def api_shopping_list_add_item():
    """Add one manual shopping line. Does not replace the rest of the list."""
    data = request.get_json(silent=True) or {}
    name = str(data.get('name', '')).strip()[:80]
    if not name:
        return jsonify({'success': False, 'error': 'name is required'}), 400
    store = _clean_store_id(data.get('store', 'aldi'))
    doc = _load_shopping_doc()
    existing = _find_general_item(doc['general'], name, store)
    if existing:
        return jsonify({'success': True, 'already_present': True, 'item': existing})
    item = {'name': name, 'store': store}
    doc['general'].append(item)
    _save_shopping_doc(doc)
    log_activity('shopping_item_added', f"Shopping item '{name}' was added for {store}", user_name=_api_actor_name())
    return jsonify({'success': True, 'already_present': False, 'item': item})


@routes_bp.route('/api/shopping_list/items/check', methods=['POST'])
def api_shopping_list_check_item():
    """Tick or untick one line. Pass name and store, or a meal:: / general:: key."""
    data = request.get_json(silent=True) or {}
    checked = bool(data.get('checked', True))
    doc = _load_shopping_doc()
    explicit = str(data.get('key', '') or '').strip()
    if explicit:
        if '\n' in explicit or len(explicit) > 200 or explicit.count('::') != 2:
            return jsonify({'success': False, 'error': 'key is not a shopping line'}), 400
        kind = explicit.split('::', 1)[0]
        if kind not in ('general', 'meal'):
            return jsonify({'success': False, 'error': 'key is not a shopping line'}), 400
        doc['checked'][explicit] = checked
        _save_shopping_doc(doc)
        return jsonify({'success': True, 'key': explicit, 'checked': checked})
    name = str(data.get('name', '')).strip()[:80]
    if not name:
        return jsonify({'success': False, 'error': 'name or key is required'}), 400
    store = _clean_store_id(data.get('store', 'aldi'))
    if _find_general_item(doc['general'], name, store) is None:
        return jsonify({'success': False, 'error': 'Item not on the list'}), 404
    key = _general_checked_key(name, store)
    doc['checked'][key] = checked
    doc['checked'].pop(f'general::{_shopping_name_key(name)}', None)
    _save_shopping_doc(doc)
    return jsonify({'success': True, 'key': key, 'checked': checked})


@routes_bp.route('/api/shopping_list/items/remove', methods=['POST'])
def api_shopping_list_remove_item():
    """Remove one manual line. Meal-plan ingredients are not stored as lines."""
    data = request.get_json(silent=True) or {}
    name = str(data.get('name', '')).strip()[:80]
    if not name:
        return jsonify({'success': False, 'error': 'name is required'}), 400
    store = _clean_store_id(data.get('store', 'aldi'))
    doc = _load_shopping_doc()
    kept = []
    removed = None
    for item in doc['general']:
        same = (
            removed is None
            and isinstance(item, dict)
            and _shopping_name_key(item.get('name')) == _shopping_name_key(name)
            and item.get('store') == store
        )
        if same:
            removed = item
            continue
        kept.append(item)
    if removed is None:
        return jsonify({'success': False, 'error': 'Item not on the list'}), 404
    doc['general'] = kept
    doc['checked'].pop(_general_checked_key(name, store), None)
    doc['checked'].pop(f'general::{_shopping_name_key(name)}', None)
    _save_shopping_doc(doc)
    log_activity('shopping_item_removed', f"Shopping item '{name}' was removed from {store}", user_name=_api_actor_name())
    return jsonify({'success': True, 'item': {'name': removed.get('name'), 'store': store}})


def _load_notes_doc():
    data = _load_json_setting('notes_kanban_json', {})
    columns = data.get('columns') if isinstance(data.get('columns'), list) else []
    notes = data.get('notes') if isinstance(data.get('notes'), list) else []
    if not columns:
        columns = [
            {'id': 'col-todo', 'title': 'To Do', 'color': '#fef08a'},
            {'id': 'col-house', 'title': 'House', 'color': '#86efac'},
            {'id': 'col-reminders', 'title': 'Reminders', 'color': '#93c5fd'},
        ]
    return columns, notes


def _save_notes_doc(columns, notes):
    AppSetting.set('notes_kanban_json', _json.dumps({'columns': columns, 'notes': notes}))


def _note_id_ok(value):
    return bool(re.fullmatch(r'[a-z0-9\-]{1,60}', str(value or '')))


@routes_bp.route('/api/notes/cards', methods=['POST'])
def api_notes_add_card():
    data = request.get_json(silent=True) or {}
    text = str(data.get('text', '')).strip()[:500]
    if not text:
        return jsonify({'success': False, 'error': 'text is required'}), 400
    columns, notes = _load_notes_doc()
    column_id = re.sub(r'[^a-z0-9\-]', '', str(data.get('column_id', '')).strip().lower())[:60]
    known = {col.get('id') for col in columns if isinstance(col, dict)}
    if column_id and column_id not in known:
        return jsonify({'success': False, 'error': 'column not found'}), 404
    if not column_id:
        column_id = columns[0].get('id') or 'col-todo'
    card = {
        'id': 'card-' + uuid.uuid4().hex[:12],
        'column_id': column_id,
        'text': text,
        'checked': False,
        'order': len(notes),
        'deleted': False,
        'deleted_at': '',
    }
    notes.append(card)
    _save_notes_doc(columns, notes)
    log_activity('note_added', f"Note '{text[:80]}' was added", user_name=_api_actor_name())
    return jsonify({'success': True, 'note': card})


@routes_bp.route('/api/notes/cards/update', methods=['POST'])
def api_notes_update_card():
    data = request.get_json(silent=True) or {}
    note_id = str(data.get('id', '')).strip().lower()
    if not _note_id_ok(note_id):
        return jsonify({'success': False, 'error': 'id is required'}), 400
    columns, notes = _load_notes_doc()
    card = next((n for n in notes if isinstance(n, dict) and str(n.get('id', '')).lower() == note_id), None)
    if card is None:
        return jsonify({'success': False, 'error': 'Note not found'}), 404
    if 'text' in data:
        text = str(data.get('text', '')).strip()[:500]
        if not text:
            return jsonify({'success': False, 'error': 'text cannot be empty'}), 400
        card['text'] = text
    if 'checked' in data:
        card['checked'] = bool(data.get('checked'))
    if 'column_id' in data:
        column_id = re.sub(r'[^a-z0-9\-]', '', str(data.get('column_id', '')).strip().lower())[:60]
        known = {col.get('id') for col in columns if isinstance(col, dict)}
        if column_id not in known:
            return jsonify({'success': False, 'error': 'column not found'}), 404
        card['column_id'] = column_id
    _save_notes_doc(columns, notes)
    return jsonify({'success': True, 'note': card})


@routes_bp.route('/api/notes/cards/remove', methods=['POST'])
def api_notes_remove_card():
    data = request.get_json(silent=True) or {}
    note_id = str(data.get('id', '')).strip().lower()
    if not _note_id_ok(note_id):
        return jsonify({'success': False, 'error': 'id is required'}), 400
    columns, notes = _load_notes_doc()
    card = next((n for n in notes if isinstance(n, dict) and str(n.get('id', '')).lower() == note_id), None)
    if card is None:
        return jsonify({'success': False, 'error': 'Note not found'}), 404
    card['deleted'] = True
    card['deleted_at'] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    _save_notes_doc(columns, notes)
    log_activity('note_removed', 'A note card was cleared', user_name=_api_actor_name())
    return jsonify({'success': True, 'note': card})


def _load_dashboard_notes():
    notes = _load_json_setting('dashboard_notes_json', [])
    return notes if isinstance(notes, list) else []


@routes_bp.route('/api/dashboard_notes/notes', methods=['POST'])
def api_dashboard_notes_add():
    data = request.get_json(silent=True) or {}
    text = str(data.get('text', '')).strip()[:500]
    if not text:
        return jsonify({'success': False, 'error': 'text is required'}), 400
    color = str(data.get('color', '')).strip()
    if color not in DASHBOARD_NOTE_COLORS:
        color = DASHBOARD_NOTE_COLORS[0]
    text_size = str(data.get('text_size', 'md')).strip().lower()
    if text_size not in ('sm', 'md', 'lg'):
        text_size = 'md'
    notes = _load_dashboard_notes()
    note = {
        'id': 'dash-' + uuid.uuid4().hex[:12],
        'text': text,
        'color': color,
        'text_size': text_size,
    }
    notes.append(note)
    AppSetting.set('dashboard_notes_json', _json.dumps(notes))
    log_activity('dashboard_note_added', f"Dashboard note '{text[:80]}' was added", user_name=_api_actor_name())
    return jsonify({'success': True, 'note': note})


@routes_bp.route('/api/dashboard_notes/notes/update', methods=['POST'])
def api_dashboard_notes_update():
    data = request.get_json(silent=True) or {}
    note_id = str(data.get('id', '')).strip()
    if not note_id:
        return jsonify({'success': False, 'error': 'id is required'}), 400
    notes = _load_dashboard_notes()
    note = next((n for n in notes if isinstance(n, dict) and str(n.get('id', '')) == note_id), None)
    if note is None:
        return jsonify({'success': False, 'error': 'Note not found'}), 404
    if 'text' in data:
        text = str(data.get('text', '')).strip()[:500]
        if not text:
            return jsonify({'success': False, 'error': 'text cannot be empty'}), 400
        note['text'] = text
    if 'color' in data:
        color = str(data.get('color', '')).strip()
        if color not in DASHBOARD_NOTE_COLORS:
            return jsonify({'success': False, 'error': 'color is not one of the dashboard colours'}), 400
        note['color'] = color
    if 'text_size' in data:
        text_size = str(data.get('text_size', '')).strip().lower()
        if text_size not in ('sm', 'md', 'lg'):
            return jsonify({'success': False, 'error': 'text_size must be sm, md, or lg'}), 400
        note['text_size'] = text_size
    AppSetting.set('dashboard_notes_json', _json.dumps(notes))
    return jsonify({'success': True, 'note': note})


@routes_bp.route('/api/dashboard_notes/notes/remove', methods=['POST'])
def api_dashboard_notes_remove():
    data = request.get_json(silent=True) or {}
    note_id = str(data.get('id', '')).strip()
    if not note_id:
        return jsonify({'success': False, 'error': 'id is required'}), 400
    notes = _load_dashboard_notes()
    kept = [n for n in notes if not (isinstance(n, dict) and str(n.get('id', '')) == note_id)]
    if len(kept) == len(notes):
        return jsonify({'success': False, 'error': 'Note not found'}), 404
    AppSetting.set('dashboard_notes_json', _json.dumps(kept))
    log_activity('dashboard_note_removed', 'A dashboard note was removed', user_name=_api_actor_name())
    return jsonify({'success': True})


@routes_bp.route('/api/meal_planner/slot', methods=['POST'])
def api_meal_planner_slot():
    """Set or clear one meal on one date. Other days stay as they are."""
    data = request.get_json(silent=True) or {}
    meal = str(data.get('meal', '')).strip().lower()
    if meal not in MEAL_TYPES:
        return jsonify({'success': False, 'error': 'meal must be breakfast, lunch, or dinner'}), 400
    try:
        day = date.fromisoformat(str(data.get('date', '')).strip())
    except ValueError:
        return jsonify({'success': False, 'error': 'date must be YYYY-MM-DD'}), 400
    value = str(data.get('value', '') or '').strip()[:120]
    stored = _load_json_setting('meal_planner_plan_json', {})
    day_key = day.isoformat()
    day_meals = dict(stored.get(day_key)) if isinstance(stored.get(day_key), dict) else {}
    if value:
        day_meals[meal] = value
    else:
        day_meals.pop(meal, None)
    if day_meals:
        stored[day_key] = day_meals
    else:
        stored.pop(day_key, None)
    stored = _drop_blank_stored_meals(stored)
    AppSetting.set('meal_planner_plan_json', _json.dumps(stored))
    log_activity(
        'meal_planner_updated',
        f"Meal planner {day_key} {meal} was set to {value or 'cleared'}",
        user_name=_api_actor_name(),
    )
    return jsonify({'success': True, 'date': day_key, 'meal': meal, 'value': value})


@routes_bp.route('/api/meal_planner/recurring', methods=['POST'])
def api_meal_planner_recurring_slot():
    """Turn one weekday meal repeat on or off. The other repeats stay put."""
    data = request.get_json(silent=True) or {}
    weekday = str(data.get('weekday', '')).strip().lower()
    meal = str(data.get('meal', '')).strip().lower()
    if weekday not in MEAL_WEEKDAY_KEYS:
        return jsonify({'success': False, 'error': 'weekday must be a full weekday name'}), 400
    if meal not in MEAL_TYPES:
        return jsonify({'success': False, 'error': 'meal must be breakfast, lunch, or dinner'}), 400
    value = str(data.get('value', '') or '').strip()[:120]
    enabled = bool(data.get('enabled', bool(value))) and bool(value)
    raw = _load_json_setting('meal_planner_recurring_json', {})
    day = dict(raw.get(weekday)) if isinstance(raw.get(weekday), dict) else {}
    day[meal] = {'enabled': enabled, 'value': value}
    raw[weekday] = day
    normalized = _normalize_meal_recurring(raw)
    AppSetting.set('meal_planner_recurring_json', _json.dumps(normalized))
    log_activity(
        'meal_planner_updated',
        f"Weekly {weekday} {meal} was set to {value or 'cleared'}",
        user_name=_api_actor_name(),
    )
    return jsonify({'success': True, 'weekday': weekday, 'meal': meal, 'enabled': enabled, 'value': value})


def _load_suggestion_list():
    data = _load_json_setting('meal_planner_suggestions_json', [])
    if not isinstance(data, list):
        return []
    return [str(item).strip() for item in data if str(item).strip()]


@routes_bp.route('/api/meal_planner/suggestions/items', methods=['POST'])
def api_meal_suggestion_add():
    data = request.get_json(silent=True) or {}
    text = str(data.get('text', '')).strip()[:80]
    if not text:
        return jsonify({'success': False, 'error': 'text is required'}), 400
    suggestions = _load_suggestion_list()
    if any(item.lower() == text.lower() for item in suggestions):
        return jsonify({'success': True, 'already_present': True, 'suggestions': suggestions})
    suggestions.append(text)
    AppSetting.set('meal_planner_suggestions_json', _json.dumps(suggestions))
    return jsonify({'success': True, 'already_present': False, 'suggestions': suggestions})


@routes_bp.route('/api/meal_planner/suggestions/remove', methods=['POST'])
def api_meal_suggestion_remove():
    data = request.get_json(silent=True) or {}
    text = str(data.get('text', '')).strip()[:80]
    if not text:
        return jsonify({'success': False, 'error': 'text is required'}), 400
    suggestions = _load_suggestion_list()
    kept = [item for item in suggestions if item.lower() != text.lower()]
    if len(kept) == len(suggestions):
        return jsonify({'success': False, 'error': 'Suggestion not found'}), 404
    AppSetting.set('meal_planner_suggestions_json', _json.dumps(kept))
    return jsonify({'success': True, 'suggestions': kept})


def _clean_ingredient(raw):
    name = str((raw or {}).get('name', '')).strip()[:80]
    if not name:
        return None
    return {
        'name': name,
        'store': _clean_store_id((raw or {}).get('store', 'aldi')),
        'qty': str((raw or {}).get('qty', '') or '').strip()[:40],
    }


@routes_bp.route('/api/meal_ingredients/items', methods=['POST'])
def api_meal_ingredient_add():
    data = request.get_json(silent=True) or {}
    meal = str(data.get('meal', '')).strip().lower()[:80]
    item = _clean_ingredient(data)
    if not meal or item is None:
        return jsonify({'success': False, 'error': 'meal and name are required'}), 400
    library = _load_json_setting('meal_ingredients_json', {})
    rows = library.get(meal) if isinstance(library.get(meal), list) else []
    if any(isinstance(row, dict) and str(row.get('name', '')).strip().lower() == item['name'].lower() for row in rows):
        return jsonify({'success': True, 'already_present': True, 'meal': meal, 'item': item})
    rows.append(item)
    library[meal] = rows
    AppSetting.set('meal_ingredients_json', _json.dumps(library))
    return jsonify({'success': True, 'already_present': False, 'meal': meal, 'item': item})


@routes_bp.route('/api/meal_ingredients/items/remove', methods=['POST'])
def api_meal_ingredient_remove():
    data = request.get_json(silent=True) or {}
    meal = str(data.get('meal', '')).strip().lower()[:80]
    name = str(data.get('name', '')).strip()[:80]
    if not meal or not name:
        return jsonify({'success': False, 'error': 'meal and name are required'}), 400
    library = _load_json_setting('meal_ingredients_json', {})
    rows = library.get(meal) if isinstance(library.get(meal), list) else []
    kept = [
        row for row in rows
        if not (isinstance(row, dict) and str(row.get('name', '')).strip().lower() == name.lower())
    ]
    if len(kept) == len(rows):
        return jsonify({'success': False, 'error': 'Ingredient not found'}), 404
    if kept:
        library[meal] = kept
    else:
        library.pop(meal, None)
    AppSetting.set('meal_ingredients_json', _json.dumps(library))
    return jsonify({'success': True, 'meal': meal, 'name': name})
