"""Read-only Gmail and primary Google Calendar event integration."""
import argparse
import json
import os
import tempfile
from datetime import datetime, timedelta, time
from pathlib import Path
from threading import Lock

GMAIL_SCOPE = 'https://www.googleapis.com/auth/gmail.readonly'
CALENDAR_READ = 'https://www.googleapis.com/auth/calendar.readonly'
CALENDAR_WRITE = 'https://www.googleapis.com/auth/calendar.events.owned'
SCOPES = [GMAIL_SCOPE, CALENDAR_WRITE]
HOME = Path(os.getenv('JARVIS_GOOGLE_DIR', Path(__file__).resolve().parent / 'data/google'))
LOCK = Lock()


def dependencies():
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request, AuthorizedSession
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise ValueError('Install Google support with ./run.sh --google-setup, then authorize with --google-auth.') from exc
    return Credentials, Request, AuthorizedSession, InstalledAppFlow


def save_token(creds):
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode='w', dir=HOME, delete=False) as f:
        f.write(creds.to_json())
        name = f.name
    os.replace(name, HOME / 'token.json')


def authorize(path):
    _, _, _, Flow = dependencies()
    creds = Flow.from_client_secrets_file(str(path), SCOPES).run_local_server(host='127.0.0.1', port=0, prompt='consent', access_type='offline')
    if not creds.has_scopes(SCOPES):
        raise ValueError('Grant Gmail read access and Calendar event access.')
    save_token(creds)
    print('Google authorization saved (Gmail read-only, Calendar events).')


def session(required=None):
    Credentials, Request, AuthorizedSession, _ = dependencies()
    with LOCK:
        token = HOME / 'token.json'
        if not token.is_file():
            raise ValueError('Google is not connected. Run ./run.sh --google-auth /path/to/client_secret.json.')
        stored = json.loads(token.read_text())
        scopes = stored.get('scopes') or []
        if isinstance(scopes, str):
            scopes = scopes.split()
        if required and not any(scope in scopes for scope in required):
            raise ValueError('Google permission missing. Run ./run.sh --google-auth /path/to/client_secret.json again.')
        creds = Credentials.from_authorized_user_file(str(token), scopes)
        if not creds.valid:
            if not creds.refresh_token:
                raise ValueError('Google authorization expired. Run --google-auth again.')
            creds.refresh(Request())
            save_token(creds)
        return AuthorizedSession(creds)


def get(client, url, **params):
    response = client.get(url, params=params, timeout=12)
    if not response.ok:
        raise ValueError(f'Google API returned HTTP {response.status_code}. Check enabled APIs and authorization.')
    return response.json()


def emails(query='is:unread', limit=8):
    url = 'https://gmail.googleapis.com/gmail/v1/users/me/messages'
    with session((GMAIL_SCOPE,)) as client:
        rows = get(client, url, q=query, maxResults=limit).get('messages', [])
        items = []
        for row in rows[:limit]:
            item = get(client, url + '/' + row['id'], format='metadata',
                       metadataHeaders=['From', 'Subject', 'Date'])
            headers = {h['name'].lower(): h['value'] for h in item.get('payload', {}).get('headers', [])}
            items.append({'from': headers.get('from', '')[:200], 'subject': headers.get('subject', '(no subject)')[:300],
                          'date': headers.get('date', '')[:80], 'snippet': item.get('snippet', '')[:600],
                          'url': 'https://mail.google.com/mail/u/0/#all/' + row['id']})
        return items


def events(period='today', now=None):
    # Use the OS timezone rules for each boundary (including DST).
    day = (now or datetime.now().astimezone()).date()
    if period == 'tomorrow':
        day += timedelta(days=1)
    start = datetime.combine(day, time.min).astimezone()
    end = datetime.combine(day + timedelta(days=7 if period == 'week' else 1), time.min).astimezone()
    with session((CALENDAR_READ, CALENDAR_WRITE)) as client:
        data = get(client, 'https://www.googleapis.com/calendar/v3/calendars/primary/events',
                   timeMin=start.isoformat(), timeMax=end.isoformat(), singleEvents='true',
                   orderBy='startTime', maxResults=20)
    return [{'title': e.get('summary', '(untitled)')[:250], 'start': e.get('start', {}).get('dateTime', e.get('start', {}).get('date', '')),
             'end': e.get('end', {}).get('dateTime', e.get('end', {}).get('date', '')),
             'location': e.get('location', '')[:200]} for e in data.get('items', [])]


def create_event(title, start, end, event_id):
    """Create only on the primary calendar, without inviting anyone."""
    url = 'https://www.googleapis.com/calendar/v3/calendars/primary/events'
    body = {'id': event_id, 'summary': title, 'start': {'dateTime': start},
            'end': {'dateTime': end}, 'reminders': {'useDefault': False,
            'overrides': [{'method': 'popup', 'minutes': 0}]}}
    with session((CALENDAR_WRITE,)) as client:
        response = client.post(url, json=body, timeout=12)
        if response.status_code == 409:
            result = get(client, url + '/' + event_id)
        elif not response.ok:
            raise ValueError(f'Google Calendar returned HTTP {response.status_code}. Check permissions and reauthorize if needed.')
        else:
            result = response.json()
        if result.get('id') != event_id or result.get('status') == 'cancelled':
            raise ValueError('Google Calendar did not confirm event creation.')
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('credentials', type=Path)
    args = parser.parse_args()
    authorize(args.credentials)
