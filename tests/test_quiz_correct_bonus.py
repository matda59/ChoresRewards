"""A correct quiz awards 20 screen minutes and migrates an old stored amount."""

import uuid

from app import app, db
from models import AppSetting, Person, TechTimeEntry


def _adult():
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['authenticated'] = True
        sess['adult_mode'] = True
    return client


def test_correct_quiz_awards_20_minutes_and_migrates_the_old_setting():
    app.config['TESTING'] = True
    client = _adult()
    suffix = uuid.uuid4().hex[:8]
    with app.app_context():
        saved = {
            key: AppSetting.get(key)
            for key in ('reward_system', 'bonus_mode', 'bonus_static', 'bonus_once_per_day', 'quiz_correct_minutes')
        }
        AppSetting.set('reward_system', 'tech_time')
        AppSetting.set('bonus_mode', 'static')
        AppSetting.set('bonus_static', '10')
        AppSetting.set('bonus_once_per_day', 'false')
        AppSetting.set('quiz_correct_minutes', '10')
        person = Person(name='Quiz Bonus {}'.format(suffix), points=3, bonus_points=0)
        db.session.add(person)
        db.session.commit()
        person_id = person.id
    try:
        wrong_amount = client.post('/award_bonus_points', json={
            'person_id': person_id,
            'bonus_points': 10,
            'quiz_correct': True,
        })
        assert wrong_amount.status_code == 400

        correct = client.post('/award_bonus_points', json={
            'person_id': person_id,
            'bonus_points': 20,
            'quiz_correct': True,
        })
        assert correct.status_code == 200, correct.get_json()
        assert correct.get_json()['bonus_awarded'] == 20
        with app.app_context():
            assert AppSetting.get('quiz_correct_minutes') == '20'
            assert AppSetting.get('bonus_static') == '10'
            entry = TechTimeEntry.query.filter_by(person_id=person_id, source='bonus').one()
            assert entry.minutes == 20

        regular = client.post('/award_bonus_points', json={
            'person_id': person_id,
            'bonus_points': 10,
        })
        assert regular.status_code == 200, regular.get_json()
        assert regular.get_json()['bonus_awarded'] == 10
    finally:
        with app.app_context():
            TechTimeEntry.query.filter_by(person_id=person_id).delete()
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
