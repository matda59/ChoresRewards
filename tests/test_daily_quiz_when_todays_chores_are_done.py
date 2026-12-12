"""The daily quiz starts when today's chores are finished.

A chore due later in the week, an optional extra, or a repeating chore for
another weekday stays on the board and must not hold the quiz back. The
celebration also has to leave the quiz on screen instead of closing itself.
"""

import uuid
from datetime import date, timedelta
from pathlib import Path

from app import app, db
from models import AppSetting, Chore, Person


ROOT = Path(__file__).resolve().parents[1]


def _finish(client, chore_id):
    resp = client.post('/complete_chore', json={'chore_id': chore_id})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body['success'] is True
    return body


def test_quiz_ready_ignores_later_extra_and_off_day_chores():
    app.config['TESTING'] = True
    client = app.test_client()
    created = {'people': [], 'chores': []}

    with app.app_context():
        AppSetting.set('timezone', 'UTC')
        today = date.today()
        other_day = (today + timedelta(days=1)).strftime('%A').lower()
        person = Person(
            name=f'Quiz Kid {uuid.uuid4().hex[:6]}',
            points=0,
            bonus_points=0,
        )
        db.session.add(person)
        db.session.flush()
        created['people'].append(person.id)

        def add(title, **kwargs):
            chore = Chore(
                title=title,
                assigned_to=person.name,
                assigned_to_id=person.id,
                points=1,
                deleted=False,
                completed=False,
                **kwargs,
            )
            db.session.add(chore)
            db.session.flush()
            created['chores'].append(chore.id)
            return chore.id

        first_today = add('Make the bed', is_daily=False, due_date=today)
        second_today = add('Feed the dog', is_daily=False, due_date=today)
        later = add('Wash the car', is_daily=False, due_date=today + timedelta(days=4))
        off_day = add(
            'Monday music practice',
            is_daily=True,
            due_date=today,
            days_of_week=other_day,
        )
        extra = add('Wipe the table', is_daily=False, due_date=today, is_extra=True)
        overdue = add(
            'Return the library books',
            is_daily=False,
            due_date=today - timedelta(days=2),
        )
        future_only = Person(
            name=f'Later Kid {uuid.uuid4().hex[:6]}',
            points=0,
            bonus_points=0,
        )
        db.session.add(future_only)
        db.session.flush()
        created['people'].append(future_only.id)
        future_chore = Chore(
            title='Pack for Saturday',
            assigned_to=future_only.name,
            assigned_to_id=future_only.id,
            points=1,
            deleted=False,
            completed=False,
            is_daily=False,
            due_date=today + timedelta(days=5),
        )
        db.session.add(future_chore)
        db.session.commit()
        created['chores'].append(future_chore.id)
        future_id = future_chore.id

    try:
        html = client.get('/').get_data(as_text=True)
        later_at = html.find(f'data-chore-id="{later}"')
        assert later_at != -1
        assert 'data-for-today="0"' in html[later_at:later_at + 80]
        today_at = html.find(f'data-chore-id="{first_today}"')
        assert today_at != -1
        assert 'data-for-today="1"' in html[today_at:today_at + 80]
        assert html.find(f'data-chore-id="{off_day}"') == -1

        first = _finish(client, first_today)
        assert first['all_done_today'] is False

        second = _finish(client, second_today)
        assert second['all_done_today'] is False

        cleared_overdue = _finish(client, overdue)
        assert cleared_overdue['all_done_today'] is True
        assert cleared_overdue['overdue'] is True

        extra_done = _finish(client, extra)
        assert extra_done['all_done_today'] is False

        later_done = _finish(client, later)
        assert later_done['all_done_today'] is False

        off_day_done = _finish(client, off_day)
        assert off_day_done['all_done_today'] is False

        only_later = _finish(client, future_id)
        assert only_later['all_done_today'] is False
    finally:
        with app.app_context():
            for chore_id in created['chores']:
                chore = db.session.get(Chore, chore_id)
                if chore:
                    db.session.delete(chore)
            for person_id in created['people']:
                person = db.session.get(Person, person_id)
                if person:
                    db.session.delete(person)
            db.session.commit()


def test_celebration_stays_open_until_the_quiz_is_taken():
    page = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
    fn = page.split('function showAllDoneCelebration', 1)[1].split('function showCelebrationWithBonus', 1)[0]
    assert 'scheduleCelebrationAutoClose()' not in fn
    assert 'pauseCelebrationAutoClose()' in fn
    assert 'dayKey(new Date(), window.APP_TIMEZONE' in fn
    choice = page.split('function showBonusChoiceScreen', 1)[1].split('function chooseBonusType', 1)[0]
    assert 'pauseCelebrationAutoClose()' in choice
    assert 'Quiz questions are not available right now' in page
    assert 'all_done_today' in page
    assert 'data-for-today="0"' in page
