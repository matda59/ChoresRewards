"""Checks from the quality pass: rate-limit addresses, hidden errors, one award."""

import threading
import uuid

from app import app, db
from auth_guard import client_ip
from models import AppSetting, Chore, Person
from routes import _unexpected_error


def test_public_client_cannot_pick_its_rate_limit_address(monkeypatch):
    monkeypatch.delenv('CR_TRUST_PROXY', raising=False)
    with app.test_request_context(
        '/',
        headers={'X-Forwarded-For': '1.1.1.1', 'CF-Connecting-IP': '9.9.9.9'},
        environ_overrides={'REMOTE_ADDR': '8.8.8.8'},
    ):
        assert client_ip() == '8.8.8.8'

    with app.test_request_context(
        '/',
        headers={'X-Forwarded-For': '1.1.1.1, 8.8.4.4', 'CF-Connecting-IP': '9.9.9.9'},
        environ_overrides={'REMOTE_ADDR': '10.0.0.2'},
    ):
        assert client_ip() == '8.8.4.4'

    monkeypatch.setenv('CR_TRUST_PROXY', '1')
    with app.test_request_context(
        '/',
        headers={'CF-Connecting-IP': '1.1.1.1', 'X-Forwarded-For': '8.8.8.8'},
        environ_overrides={'REMOTE_ADDR': '8.8.4.4'},
    ):
        assert client_ip() == '1.1.1.1'


def test_unexpected_errors_do_not_include_the_exception_text():
    secret = 'sqlite path /app/instance/database.db should stay in the log'
    with app.test_request_context('/complete_chore', method='POST'):
        response, status = _unexpected_error(RuntimeError(secret), 400)
    assert status == 400
    body = response.get_json()
    assert body['success'] is False
    assert secret not in body['error']
    assert 'database.db' not in body['error']


def test_child_session_can_receive_the_configured_bonus_only():
    app.config['TESTING'] = True
    name = f'Bonus Kid {uuid.uuid4().hex[:8]}'
    with app.app_context():
        person = Person(name=name, points=0, bonus_points=0, is_admin=False)
        db.session.add(person)
        db.session.commit()
        person_id = person.id
        saved = {key: AppSetting.get(key) for key in ('bonus_mode', 'bonus_static', 'bonus_once_per_day')}
        AppSetting.set('bonus_mode', 'static')
        AppSetting.set('bonus_static', '10')
        AppSetting.set('bonus_once_per_day', 'true')
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['authenticated'] = True
        sess['adult_mode'] = False
        sess['person_id'] = person_id
        sess['person_name'] = name
    try:
        too_much = client.post('/award_bonus_points', json={'person_id': person_id, 'bonus_points': 999})
        assert too_much.status_code == 400
        awarded = client.post('/award_bonus_points', json={'person_id': person_id, 'bonus_points': 10})
        assert awarded.status_code == 200
        assert awarded.get_json()['success'] is True
        again = client.post('/award_bonus_points', json={'person_id': person_id, 'bonus_points': 10})
        assert again.status_code == 400
        with app.app_context():
            saved_person = db.session.get(Person, person_id)
            assert saved_person.points == 10
    finally:
        with app.app_context():
            person = db.session.get(Person, person_id)
            if person:
                db.session.delete(person)
            for key, value in saved.items():
                if value is None:
                    row = AppSetting.query.filter_by(key=key).first()
                    if row:
                        db.session.delete(row)
                else:
                    AppSetting.set(key, value)
            db.session.commit()


def test_two_completions_award_the_chore_once():
    app.config['TESTING'] = True
    name = f'Race Kid {uuid.uuid4().hex[:8]}'
    with app.app_context():
        person = Person(name=name, points=0, bonus_points=0)
        db.session.add(person)
        db.session.commit()
        chore = Chore(
            title='Race tidy',
            assigned_to=person.name,
            assigned_to_id=person.id,
            points=1,
            is_daily=False,
            completed=False,
            deleted=False,
        )
        db.session.add(chore)
        db.session.commit()
        person_id, chore_id = person.id, chore.id

    statuses = []

    def complete():
        client = app.test_client()
        with client.session_transaction() as sess:
            sess['authenticated'] = True
            sess['adult_mode'] = True
        response = client.post('/complete_chore', json={'chore_id': chore_id})
        statuses.append(response.status_code)

    first = threading.Thread(target=complete)
    second = threading.Thread(target=complete)
    first.start()
    second.start()
    first.join()
    second.join()
    try:
        assert sorted(statuses) == [200, 409]
        with app.app_context():
            saved = db.session.get(Person, person_id)
            assert saved.points == 1
            saved_chore = db.session.get(Chore, chore_id)
            assert saved_chore.completed is True
    finally:
        with app.app_context():
            chore = db.session.get(Chore, chore_id)
            if chore:
                db.session.delete(chore)
            person = db.session.get(Person, person_id)
            if person:
                db.session.delete(person)
            db.session.commit()


def test_image_includes_the_challenge_question_bank():
    dockerfile = open('dockerfile', encoding='utf-8').read()
    assert 'COPY quiz_challenge.py' in dockerfile
