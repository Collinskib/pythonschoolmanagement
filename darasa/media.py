"""Media provider interface (blueprint §9 — Option C).

All live-room calls sit behind one internal interface so the provider can be
swapped. The shipped provider talks to a LiveKit server (self-hosted or
LiveKit Cloud) — LiveKit access tokens are standard JWTs, and host controls
use its Room Service REST API.

Configure via environment:

    LIVEKIT_URL         wss://darasa-media.example.com  (or https://…)
    LIVEKIT_API_KEY     APIxxxxxxxx
    LIVEKIT_API_SECRET  …
    LIVEKIT_WEBHOOK_SECRET  optional — verifies POST /darasa/media-events/

When unset, the module stays fully usable — scheduling, Subject Spaces,
attendance and content all work — but the room page tells users live media
is not configured yet instead of silently failing.
"""
import hashlib
import hmac
import json
import logging
from datetime import timedelta

import jwt
import requests
from django.conf import settings
from django.utils import timezone

log = logging.getLogger(__name__)

TOKEN_TTL = timedelta(hours=2)
API_TIMEOUT = 8


def _conf():
    return {
        'url': getattr(settings, 'LIVEKIT_URL', '') or '',
        'key': getattr(settings, 'LIVEKIT_API_KEY', '') or '',
        'secret': getattr(settings, 'LIVEKIT_API_SECRET', '') or '',
        'webhook_secret': getattr(settings, 'LIVEKIT_WEBHOOK_SECRET', '') or '',
    }


def media_configured():
    c = _conf()
    return bool(c['url'] and c['key'] and c['secret'])


def media_status():
    return {
        'configured': media_configured(),
        'provider': 'livekit' if media_configured() else None,
        'url': _conf()['url'],
    }


# ---------------------------------------------------------------------------
# Join tokens (VC-05): short-lived signed token the media server accepts
# ---------------------------------------------------------------------------
def issue_join_token(*, room_name, identity, display_name, role, jti):
    """Return a signed LiveKit access token, or None when unconfigured.

    role: 'HOST' | 'COHOST' | 'OBSERVER' | 'STUDENT' — observers subscribe
    only; learners cannot publish before admit (waiting area)."""
    c = _conf()
    if not media_configured():
        return None
    now = timezone.now()
    grants = {
        'roomJoin': True,
        'room': room_name,
        'canPublish': role in ('HOST', 'COHOST'),
        'canSubscribe': True,
        'canPublishData': True,
        'hidden': role == 'OBSERVER',
    }
    payload = {
        'iss': c['key'],
        'sub': identity,
        'jti': jti,
        'name': display_name,
        'nbf': int(now.timestamp()) - 10,
        'exp': int((now + TOKEN_TTL).timestamp()),
        'video': grants,
        'metadata': json.dumps({'role': role}),
    }
    return jwt.encode(payload, c['secret'], algorithm='HS256')


def ws_url():
    """Browser-facing websocket URL for the LiveKit client."""
    url = _conf()['url']
    if url.startswith('https://'):
        return 'wss://' + url[len('https://'):]
    if url.startswith('http://'):
        return 'ws://' + url[len('http://'):]
    return url


# ---------------------------------------------------------------------------
# Host controls via LiveKit Room Service REST API (VC-06, VC-20)
# ---------------------------------------------------------------------------
def _api_jwt():
    c = _conf()
    now = timezone.now()
    payload = {
        'iss': c['key'],
        'nbf': int(now.timestamp()) - 10,
        'exp': int((now + timedelta(minutes=5)).timestamp()),
        'video': {'roomAdmin': True, 'room': ''},
    }
    return jwt.encode(payload, c['secret'], algorithm='HS256')


def _api_url(path):
    url = _conf()['url'].rstrip('/')
    if url.startswith('wss://'):
        url = 'https://' + url[len('wss://'):]
    elif url.startswith('ws://'):
        url = 'http://' + url[len('ws://'):]
    return f'{url}/twirp/livekit.RoomService/{path}'


def _call(path, body):
    """Best-effort Room Service call — returns (ok, detail)."""
    if not media_configured():
        return False, 'Media server not configured.'
    try:
        resp = requests.post(
            _api_url(path), json=body, timeout=API_TIMEOUT,
            headers={
                'Authorization': f'Bearer {_api_jwt()}',
                'Content-Type': 'application/json',
            })
        if 200 <= resp.status_code < 300:
            return True, ''
        return False, f'{path} failed: HTTP {resp.status_code}'
    except requests.RequestException as exc:
        log.warning('LiveKit %s failed: %s', path, exc)
        return False, f'{path} failed: {exc}'


def create_room(room_name, *, max_participants=100, empty_timeout=300):
    return _call('CreateRoom', {
        'name': room_name,
        'maxParticipants': max_participants,
        'emptyTimeout': empty_timeout,
    })


def remove_participant(room_name, identity):
    return _call('RemoveParticipant', {
        'room': room_name, 'identity': identity})


def mute_participant(room_name, identity, track_sid='', muted=True):
    return _call('MutePublishedTrack', {
        'room': room_name, 'identity': identity,
        'trackSid': track_sid, 'muted': muted})


def delete_room(room_name):
    return _call('DeleteRoom', {'room': room_name})


def update_room_metadata(room_name, metadata):
    return _call('UpdateRoomMetadata', {
        'room': room_name, 'metadata': metadata})


# ---------------------------------------------------------------------------
# Webhook verification (POST /darasa/media-events/)
# ---------------------------------------------------------------------------
def verify_webhook(raw_body, auth_header):
    """Verify a LiveKit webhook Authorization JWT.

    LiveKit signs webhook requests with a JWT whose sha256 claim matches the
    body hash. Returns the decoded event dict or None."""
    c = _conf()
    secret = c['webhook_secret'] or c['secret']
    if not (secret and auth_header and auth_header.startswith('Bearer ')):
        return None
    token = auth_header[len('Bearer '):]
    try:
        claims = jwt.decode(token, secret, algorithms=['HS256'])
    except jwt.PyJWTError:
        return None
    digest = hashlib.sha256(raw_body).hexdigest()
    if claims.get('sha256') and not hmac.compare_digest(
            claims['sha256'], digest):
        return None
    try:
        return json.loads(raw_body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return None
