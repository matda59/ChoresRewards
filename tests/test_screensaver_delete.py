"""Removing a screensaver photo has to remove the file and the list entry.

The old delete rewrote the name with secure_filename, dropped the list entry
first, and returned "File not found" when the entry was already gone. The
file stayed on disk and the next config poll put it back in the slideshow.
"""

import io
import json
import os
import uuid

from app import app
from models import AppSetting
from routes import (
    _get_screensaver_photos,
    _load_removed_names,
    _save_screensaver_photos,
    _screensaver_upload_folder,
)


def _client():
    app.config['TESTING'] = True
    return app.test_client()


def _snapshot():
    with app.app_context():
        folder = _screensaver_upload_folder()
        removed_path = os.path.join(folder, '.removed.json')
        removed = None
        if os.path.isfile(removed_path):
            with open(removed_path, 'r', encoding='utf-8') as handle:
                removed = handle.read()
        return {
            'photos': AppSetting.get('screensaver_photos_json', '[]'),
            'removed_path': removed_path,
            'removed': removed,
        }


def _restore(snapshot, extra_files):
    with app.app_context():
        AppSetting.set('screensaver_photos_json', snapshot['photos'])
        for path in extra_files:
            if path and os.path.isfile(path):
                os.remove(path)
        removed_path = snapshot['removed_path']
        if snapshot['removed'] is None:
            if os.path.isfile(removed_path):
                os.remove(removed_path)
        else:
            with open(removed_path, 'w', encoding='utf-8') as handle:
                handle.write(snapshot['removed'])


def _names():
    with app.app_context():
        return [p.get('filename') for p in _get_screensaver_photos()]


def test_delete_removes_file_and_entry_and_a_second_delete_succeeds():
    client = _client()
    snapshot = _snapshot()
    created = []
    try:
        uploaded = client.post(
            '/api/screensaver/upload',
            data={'photos': (io.BytesIO(b'\xff\xd8\xff\xd9'), 'holiday.jpg')},
            content_type='multipart/form-data',
        )
        body = uploaded.get_json()
        assert uploaded.status_code == 200
        assert body['success'] is True
        # The list stores filenames, not URLs. Find the file this upload added.
        with app.app_context():
            before = {p.get('filename') for p in json.loads(snapshot['photos'] or '[]')}
            added = [p for p in _get_screensaver_photos() if p.get('filename') not in before]
        assert len(added) == 1
        filename = added[0]['filename']
        with app.app_context():
            path = os.path.join(_screensaver_upload_folder(), filename)
        created.append(path)
        assert os.path.isfile(path)

        deleted = client.post('/api/screensaver/delete', json={'filename': filename})
        deleted_body = deleted.get_json()
        assert deleted.status_code == 200
        assert deleted_body['success'] is True
        assert not os.path.isfile(path)
        assert filename not in _names()
        assert all(filename not in url for url in deleted_body['photos'])

        again = client.post('/api/screensaver/delete', json={'filename': filename})
        again_body = again.get_json()
        assert again.status_code == 200
        assert again_body['success'] is True
        assert filename not in _names()
        assert not os.path.isfile(path)
    finally:
        _restore(snapshot, created)


def test_delete_matches_a_name_secure_filename_would_rewrite():
    client = _client()
    snapshot = _snapshot()
    filename = f"family photo {uuid.uuid4().hex[:8]}.jpg"
    created = []
    try:
        with app.app_context():
            folder = _screensaver_upload_folder()
            path = os.path.join(folder, filename)
            with open(path, 'wb') as handle:
                handle.write(b'\xff\xd8\xff\xd9')
            created.append(path)
            photos = _get_screensaver_photos()
            photos.append({'filename': filename, 'uploaded_at': 'test'})
            _save_screensaver_photos(photos)

        deleted = client.post('/api/screensaver/delete', json={'filename': filename})
        body = deleted.get_json()
        assert deleted.status_code == 200, body
        assert body['success'] is True
        assert not os.path.isfile(path)
        assert filename not in _names()

        # The rewritten form ("family_photo_….jpg") must hit the same file too.
        # The file is already gone; a second request is still success.
        secured = filename.replace(' ', '_')
        again = client.post('/api/screensaver/delete', json={'filename': secured})
        assert again.status_code == 200
        assert again.get_json()['success'] is True
    finally:
        _restore(snapshot, created)


def test_missing_file_clears_the_dangling_entry():
    client = _client()
    snapshot = _snapshot()
    filename = f"ss_missing_{uuid.uuid4().hex[:8]}.jpg"
    try:
        with app.app_context():
            photos = _get_screensaver_photos()
            photos.append({'filename': filename, 'uploaded_at': 'test'})
            _save_screensaver_photos(photos)

        deleted = client.post('/api/screensaver/delete', json={'filename': filename})
        body = deleted.get_json()
        assert deleted.status_code == 200
        assert body['success'] is True
        assert filename not in _names()
        assert all(filename not in url for url in body['photos'])
    finally:
        _restore(snapshot, [])


def test_file_without_a_list_entry_is_deleted_and_not_adopted_again():
    client = _client()
    snapshot = _snapshot()
    filename = f"ss_orphan_{uuid.uuid4().hex[:8]}.jpg"
    created = []
    try:
        with app.app_context():
            path = os.path.join(_screensaver_upload_folder(), filename)
            with open(path, 'wb') as handle:
                handle.write(b'\xff\xd8\xff\xd9')
            created.append(path)
        assert filename not in _names()

        deleted = client.post('/api/screensaver/delete', json={'filename': filename})
        body = deleted.get_json()
        assert deleted.status_code == 200
        assert body['success'] is True
        assert not os.path.isfile(path)
        assert filename not in _names()

        # Putting the file back must not put it in the slideshow again.
        # It stays on disk so Scan Folder can pick that same name up.
        with app.app_context():
            with open(path, 'wb') as handle:
                handle.write(b'\xff\xd8\xff\xd9')
        config = client.get('/api/screensaver/config')
        assert config.status_code == 200
        assert filename not in _names()
        assert os.path.isfile(path)

        scanned = client.post('/api/screensaver/rescan')
        scan_body = scanned.get_json()
        assert scanned.status_code == 200
        assert scan_body['success'] is True
        assert filename in _names()
        assert os.path.isfile(path)
        with app.app_context():
            assert filename not in _load_removed_names(_screensaver_upload_folder())
    finally:
        _restore(snapshot, created)


def test_config_drops_entries_whose_files_are_gone():
    client = _client()
    snapshot = _snapshot()
    filename = f"ss_dangling_{uuid.uuid4().hex[:8]}.jpg"
    try:
        with app.app_context():
            photos = _get_screensaver_photos()
            photos.append({'filename': filename, 'uploaded_at': 'test'})
            _save_screensaver_photos(photos)
        assert filename in _names()

        config = client.get('/api/screensaver/config')
        assert config.status_code == 200
        assert config.get_json()['success'] is True
        assert 'lite' in config.get_json()
        assert filename not in _names()
        assert all(filename not in url for url in config.get_json()['photos'])
    finally:
        _restore(snapshot, [])
