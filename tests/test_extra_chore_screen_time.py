"""Extra chores pay 10–20 minutes of screen time, not the old 1-point minute.

The catalog stores an effort score in the same column as points and cash.
Tech Time used to treat that score as minutes, so a 1-point extra paid 1 minute.
"""

import json
import re
import uuid
from pathlib import Path

from app import app, db
from models import (
    AppSetting,
    Chore,
    Person,
    TechTimeEntry,
    extra_chore_screen_minutes,
    minutes_from_points,
    tech_minutes_for_chore,
    tech_time_balance,
)
from routes import raise_extra_chore_screen_time


def test_effort_scores_map_into_ten_to_twenty_minutes():
    assert extra_chore_screen_minutes(1) == 10
    assert extra_chore_screen_minutes(2) == 13
    assert extra_chore_screen_minutes(3) == 15
    assert extra_chore_screen_minutes(4) == 18
    assert extra_chore_screen_minutes(5) == 20
    assert extra_chore_screen_minutes(0) == 15
    assert extra_chore_screen_minutes(None) == 15
    assert extra_chore_screen_minutes('nope') == 15
    assert extra_chore_screen_minutes(0.5) == 10
    assert extra_chore_screen_minutes(8) == 10
    assert extra_chore_screen_minutes(9) == 10
    assert extra_chore_screen_minutes(10) == 10
    assert extra_chore_screen_minutes(12) == 12
    assert extra_chore_screen_minutes(25) == 25

    regular = Chore(title='Dishes', points=1, is_extra=False)
    extra = Chore(title='Wipe the table', points=1, is_extra=True)
    assert tech_minutes_for_chore(regular) == 1
    assert minutes_from_points(regular.points) == 1
    assert tech_minutes_for_chore(extra) == 10
    bigger = Chore(title='Cook dinner', points=5, is_extra=True)
    assert tech_minutes_for_chore(bigger) == 20
    kept = Chore(title='Already set', points=15, is_extra=True)
    assert tech_minutes_for_chore(kept) == 15


def _remember(*keys):
    return {key: AppSetting.get(key) for key in keys}


def _restore_settings(saved):
    for key, value in saved.items():
        row = AppSetting.query.filter_by(key=key).first()
        if value is None:
            if row:
                db.session.delete(row)
        else:
            if row:
                row.value = value
            else:
                db.session.add(AppSetting(key=key, value=value))
    db.session.commit()


def test_migration_raises_only_extra_screen_time_and_is_idempotent():
    app.config['TESTING'] = True
    suffix = uuid.uuid4().hex[:8]
    with app.app_context():
        saved = _remember('reward_system', 'extra_chores_json')
        AppSetting.set_reward_system('points')
        person = Person(name='Extra Minutes {}'.format(suffix), points=4, bonus_points=0)
        db.session.add(person)
        db.session.commit()
        regular = Chore(
            title='Regular {}'.format(suffix),
            assigned_to=person.name,
            assigned_to_id=person.id,
            points=1,
            is_extra=False,
            deleted=False,
        )
        easy = Chore(
            title='Toys {}'.format(suffix),
            assigned_to=person.name,
            assigned_to_id=person.id,
            points=1,
            is_extra=True,
            deleted=False,
        )
        medium = Chore(
            title='Vacuum {}'.format(suffix),
            assigned_to=person.name,
            assigned_to_id=person.id,
            points=2,
            is_extra=True,
            deleted=False,
        )
        short_minutes = Chore(
            title='Short {}'.format(suffix),
            assigned_to=person.name,
            assigned_to_id=person.id,
            points=8,
            is_extra=True,
            deleted=False,
        )
        already = Chore(
            title='Long {}'.format(suffix),
            assigned_to=person.name,
            assigned_to_id=person.id,
            points=15,
            is_extra=True,
            deleted=False,
        )
        db.session.add_all([regular, easy, medium, short_minutes, already])
        db.session.commit()
        ids = {
            'regular': regular.id,
            'easy': easy.id,
            'medium': medium.id,
            'short': short_minutes.id,
            'already': already.id,
            'person': person.id,
        }
        AppSetting.set('extra_chores_json', json.dumps([
            {'id': 'toys' + suffix, 'title': 'Toys', 'points': 1, 'min_age': 3, 'icon': '🧸', 'enabled': True, 'sort_order': 0},
            {'id': 'cook' + suffix, 'title': 'Cook', 'points': 5, 'min_age': 10, 'icon': '🍳', 'enabled': True, 'sort_order': 1},
            {'id': 'kept' + suffix, 'title': 'Kept', 'points': 12, 'min_age': 6, 'icon': '🧹', 'enabled': True, 'sort_order': 2},
        ]))
        try:
            assert raise_extra_chore_screen_time() == 0
            assert db.session.get(Chore, ids['easy']).points == 1
            catalog = json.loads(AppSetting.get('extra_chores_json'))
            assert catalog[0]['points'] == 1

            AppSetting.set_reward_system('tech_time')
            changed = raise_extra_chore_screen_time()
            assert changed >= 1
            assert db.session.get(Chore, ids['regular']).points == 1
            assert db.session.get(Chore, ids['easy']).points == 10
            assert db.session.get(Chore, ids['medium']).points == 13
            assert db.session.get(Chore, ids['short']).points == 10
            assert db.session.get(Chore, ids['already']).points == 15
            catalog = json.loads(AppSetting.get('extra_chores_json'))
            by_id = {item['id']: item['points'] for item in catalog}
            assert by_id['toys' + suffix] == 10
            assert by_id['cook' + suffix] == 20
            assert by_id['kept' + suffix] == 12
            assert 'screen_minutes' not in catalog[0]

            again = raise_extra_chore_screen_time()
            assert again == 0
            assert db.session.get(Chore, ids['easy']).points == 10
            assert db.session.get(Chore, ids['regular']).points == 1
        finally:
            for chore_id in (ids['regular'], ids['easy'], ids['medium'], ids['short'], ids['already']):
                chore = db.session.get(Chore, chore_id)
                if chore:
                    db.session.delete(chore)
            person = db.session.get(Person, ids['person'])
            if person:
                db.session.delete(person)
            _restore_settings(saved)


def test_claim_complete_and_board_show_mapped_minutes():
    app.config['TESTING'] = True
    client = app.test_client()
    suffix = uuid.uuid4().hex[:8]
    with app.app_context():
        saved = _remember('reward_system', 'extra_chores_json', 'timezone')
        AppSetting.set('timezone', 'Australia/Melbourne')
        AppSetting.set_reward_system('tech_time')
        person = Person(name='Claim Extra {}'.format(suffix), points=3, bonus_points=0, age=8)
        db.session.add(person)
        db.session.commit()
        person_id = person.id
        regular = Chore(
            title='Brush {}'.format(suffix),
            assigned_to=person.name,
            assigned_to_id=person.id,
            points=1,
            is_extra=False,
            deleted=False,
        )
        db.session.add(regular)
        db.session.commit()
        regular_id = regular.id
        extra_id = 'wipe' + suffix
        AppSetting.set('extra_chores_json', json.dumps([{
            'id': extra_id,
            'title': 'Wipe the table {}'.format(suffix),
            'points': 1,
            'min_age': 4,
            'icon': '🧽',
            'enabled': True,
            'sort_order': 0,
        }]))
    claimed_id = None
    try:
        listed = client.get('/api/extra_chores')
        assert listed.status_code == 200
        extra = next(item for item in listed.get_json()['extras'] if item['id'] == extra_id)
        assert extra['points'] == 10
        assert extra['screen_minutes'] == 10

        claimed = client.post('/api/extra_chores/claim', json={
            'extra_id': extra_id,
            'person_id': person_id,
        })
        assert claimed.status_code == 200, claimed.get_data(as_text=True)
        body = claimed.get_json()
        assert body['points'] == 10
        assert body['screen_minutes'] == 10
        claimed_id = body['chore_id']

        page = client.get('/').get_data(as_text=True)
        assert _badge_before(page, 'Wipe the table {}'.format(suffix)) == '10m'
        assert _badge_before(page, 'Brush {}'.format(suffix)) == '1m'

        settings = client.get('/settings/extras').get_data(as_text=True)
        assert '10 to 20 minutes' in settings
        assert extra_id in settings
        assert 'screen_minutes' in settings

        done = client.post('/complete_chore', json={'chore_id': claimed_id})
        assert done.status_code == 200
        assert done.get_json()['minutes_awarded'] == 10
        with app.app_context():
            assert tech_time_balance(person_id) == 10

        regular_done = client.post('/complete_chore', json={'chore_id': regular_id})
        assert regular_done.get_json()['minutes_awarded'] == 1
        with app.app_context():
            assert tech_time_balance(person_id) == 11

        undone = client.post('/undo_complete_chore', json={'chore_id': claimed_id})
        assert undone.status_code == 200
        with app.app_context():
            assert tech_time_balance(person_id) == 1
            assert db.session.get(Person, person_id).points == 3
    finally:
        with app.app_context():
            TechTimeEntry.query.filter_by(person_id=person_id).delete(synchronize_session=False)
            for chore_id in (claimed_id, regular_id):
                chore = db.session.get(Chore, chore_id) if chore_id else None
                if chore:
                    db.session.delete(chore)
            person = db.session.get(Person, person_id)
            if person:
                db.session.delete(person)
            _restore_settings(saved)


def test_points_and_cash_extras_keep_their_amounts():
    app.config['TESTING'] = True
    client = app.test_client()
    suffix = uuid.uuid4().hex[:8]
    with app.app_context():
        saved = _remember('reward_system', 'extra_chores_json')
        AppSetting.set_reward_system('points')
        person = Person(name='Points Extra {}'.format(suffix), points=0, bonus_points=0, age=8)
        db.session.add(person)
        db.session.commit()
        person_id = person.id
        extra_id = 'fold' + suffix
        AppSetting.set('extra_chores_json', json.dumps([{
            'id': extra_id,
            'title': 'Fold laundry {}'.format(suffix),
            'points': 2,
            'min_age': 5,
            'icon': '👕',
            'enabled': True,
            'sort_order': 0,
        }]))
    claimed_id = None
    try:
        claimed = client.post('/api/extra_chores/claim', json={
            'extra_id': extra_id,
            'person_id': person_id,
        })
        assert claimed.status_code == 200, claimed.get_data(as_text=True)
        assert claimed.get_json()['points'] == 2
        claimed_id = claimed.get_json()['chore_id']
        page = client.get('/').get_data(as_text=True)
        shown = _badge_before(page, 'Fold laundry {}'.format(suffix))
        assert shown in ('2', '2.0')
        assert 'm' not in shown

        with app.app_context():
            AppSetting.set_reward_system('cash')
        cash_page = client.get('/').get_data(as_text=True)
        assert _badge_before(cash_page, 'Fold laundry {}'.format(suffix)) == '$2.00'
    finally:
        with app.app_context():
            chore = db.session.get(Chore, claimed_id) if claimed_id else None
            if chore:
                db.session.delete(chore)
            person = db.session.get(Person, person_id)
            if person:
                db.session.delete(person)
            _restore_settings(saved)


def _badge_before(html, title):
    marker = 'class="chore-title">{}'.format(title)
    at = html.find(marker)
    assert at != -1, title
    window = html[max(0, at - 500):at]
    values = re.findall(r'chore-points-value">([^<]*)', window)
    assert values, window
    return values[-1]


def test_meal_vote_buttons_are_compact_and_not_on_the_kitchen_tile():
    root = Path(__file__).resolve().parents[1]
    css = (root / 'static/css/styles.css').read_text(encoding='utf-8')
    start = css.find('\n.meal-vote-btn {')
    assert start != -1
    block = css[start:css.find('}', start)]
    assert 'min-height: 32px' in block
    assert 'min-width: 32px' in block
    assert 'height: 32px' in block
    assert 'margin: 0' in block
    assert 'border-radius: 6px' in block
    assert '999px' not in block
    icon = css[css.find('.meal-vote-btn i {'):]
    icon_block = icon[:icon.find('}')]
    assert 'font-size: 0.7rem' in icon_block

    html = (root / 'templates/index.html').read_text(encoding='utf-8')
    assert html.count('fa-thumbs-up') == 1
    assert html.count('fa-thumbs-down') == 1
    assert 'meal-vote-btn' in html
    meals = html[html.find('Meals Today'):html.find('Upcoming Events')]
    assert 'fa-thumbs' not in meals
    assert 'meal-vote-btn' not in meals
