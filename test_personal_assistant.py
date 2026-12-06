import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
from calendar_commands import parse_event

from personal_assistant import Intent, PersonalAssistant, parse_intent
import google_personal


class IntentTests(unittest.TestCase):
    def test_open_desktop_apps_from_voice_or_console(self):
        for phrase, app in (
            ('Jarvis, open Zen Browser.', 'zen'),
            ('Can you launch Wez Term?', 'wezterm'),
            ('Jarvis, OpenWest term', 'wezterm'),
            ('Open system settings', 'settings'),
            ('Open the file manager please', 'files'),
            ('Open Files', 'files'),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_intent(phrase), Intent('desktop_app', app))
        self.assertIsNone(parse_intent('Explain how to open Settings'))
        self.assertIsNone(parse_intent('Open WezTerm and run echo hello'))

    def test_youtube_direct_and_search(self):
        self.assertEqual(parse_intent('Can you open YouTube to Nexpo?'), Intent('browser_open','https://www.youtube.com/@Nexpo'))
        self.assertEqual(parse_intent('Open YouTube to @SomeCreator'), Intent('browser_open','https://www.youtube.com/@SomeCreator'))
        self.assertEqual(parse_intent('Search YouTube for Python tutorials'),Intent('browser_search','Python tutorials','youtube'))
        self.assertEqual(parse_intent('Open YouTube to music tutorials'), Intent('browser_search','music tutorials','youtube'))
    def test_more_youtube_phrases(self):
        for command in ('Open up YouTube', 'Can you access YouTube?', 'Take me to YouTube'):
            self.assertEqual(parse_intent(command), Intent('browser_open','https://www.youtube.com/'))
        for command in ('Pull up Nexpo on YouTube', 'Go to YouTube and go to Nexpo', 'Open You Tube to Nexpo'):
            self.assertEqual(parse_intent(command), Intent('browser_open','https://www.youtube.com/@Nexpo'))
        self.assertEqual(parse_intent('Watch Python tutorials on YouTube'), Intent('browser_search','Python tutorials','youtube'))
    def test_spotify_not_intercepted(self):
        self.assertIsNone(parse_intent('Play Wildflower by Billie Eilish'))
        self.assertIsNone(parse_intent('Open https://open.spotify.com/track/0ssxoYXlw70MY4lh3JsI9q'))
        self.assertIsNone(parse_intent('Explain how to open YouTube'))
        self.assertIsNone(parse_intent('Search the web for news'))
    def test_personal_commands(self):
        for command, expected in [
            ('Remember that I like Python', Intent('remember','I like Python')),
            ('What do you remember about me?', Intent('memories')),
            ('Forget memory 2', Intent('forget','2')),
            ('Remind me in thirty minutes to stretch', Intent('remind','stretch','thirty minutes')),
            ('Remind me to stretch in 30 minutes', Intent('remind','stretch','30 minutes')),
            ('Find my documents about tau pathology', Intent('files','tau pathology')),
            ('Summarize my unread emails', Intent('email','is:unread','summary')),
            ('What’s my schedule tomorrow?', Intent('calendar','tomorrow')),
            ('What meetings do I have this week?', Intent('calendar','week')),
        ]:
            with self.subTest(command=command): self.assertEqual(parse_intent(command),expected)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.app=PersonalAssistant(self.root/'personal.db'); self.app.initialize()

    def test_app_actions_use_the_installed_desktop_entries(self):
        with patch('desktop.shutil.which', return_value='/usr/bin/gtk-launch'), patch('desktop.subprocess.Popen') as start:
            start.return_value.wait.return_value = 0
            for name, entry in (
                ('Zen Browser', 'zen-browser.desktop'),
                ('WezTerm', 'org.wezfurlong.wezterm.desktop'),
                ('Settings', 'org.gnome.Settings.desktop'),
                ('Files', 'org.gnome.Nautilus.desktop'),
            ):
                with self.subTest(app=name):
                    intent = self.app.route(f'Open {name}')
                    self.assertEqual(self.app.execute(intent).text, f'Opening {name}.')
                    self.assertEqual(start.call_args.args[0], ['/usr/bin/gtk-launch', entry])
            count = start.call_count
            self.assertIn('Choose Zen Browser', self.app.execute(Intent('desktop_app', 'arbitrary.desktop')).text)
            self.assertEqual(start.call_count, count)

    def test_memory_persists_and_forget(self):
        self.app.execute(Intent('remember','My language is Python'))
        reopened=PersonalAssistant(self.app.path); reopened.initialize()
        self.assertIn('My language is Python',reopened.context('What language?'))
        self.assertIn('1. My language is Python',reopened.execute(Intent('memories')).text)
        reopened.execute(Intent('forget','1'))
        self.assertEqual(reopened.context('Python'),[])
    def test_reminder_persistence_and_notification(self):
        with patch('personal_assistant.time.time',return_value=100):
            self.app.execute(Intent('remind','stretch','30 seconds'))
        other=PersonalAssistant(self.app.path); other.initialize()
        with patch('personal_assistant.notify',return_value=True) as send:
            other.tick(129); send.assert_not_called()
            other.tick(130); other.tick(140); send.assert_called_once_with('stretch')
        self.assertEqual(other.execute(Intent('reminders')).text,'No pending reminders.')
    def test_reminder_failure_and_cancel(self):
        with patch('personal_assistant.time.time',return_value=100): self.app.execute(Intent('remind','test','1 second'))
        with patch('personal_assistant.notify',return_value=False): self.app.tick(101)
        self.assertIn('notification unavailable', self.app.execute(Intent('reminders')).text)
        self.app.execute(Intent('cancel','1'))
        self.assertEqual(self.app.execute(Intent('reminders')).text,'No pending reminders.')
    def test_watch(self):
        folder=self.root/'docs'; folder.mkdir(); target=folder/'download.pdf'
        with patch('personal_assistant.Path.home',return_value=self.root): self.app.execute(Intent('watch',str(target)))
        with patch('personal_assistant.notify',return_value=True) as send:
            self.app.tick(); send.assert_not_called(); target.touch(); self.app.tick(); send.assert_called_once()
    def test_semantic_index_and_stale_file(self):
        folder=self.root/'docs'; folder.mkdir()
        a=folder/'science.txt'; a.write_text('Neurons and protein aggregates')
        b=folder/'recipe.md'; b.write_text('Pasta and tomatoes')
        (folder/'credentials.txt').write_text('fake secret'); (folder/'.hidden.txt').write_text('hidden')
        (folder/'symlink.txt').symlink_to(a)
        def fake_embed(texts, query=False):
            return [[1.,0.] if query or 'Neurons' in t else [0.,1.] for t in texts]
        with patch('personal_assistant.Path.home',return_value=self.root), patch('personal_assistant.embed',side_effect=fake_embed):
            self.assertIn('Indexed 2 documents',self.app.index(folder))
            self.assertIn('2 unchanged',self.app.index(folder))
            self.assertEqual(self.app.search('neurodegeneration')[0]['path'],str(a))
            a.write_text('changed contents')
            self.assertEqual([x['path'] for x in self.app.search('neurodegeneration')],[str(b)])
            self.app.execute(Intent('clear_index'))
            self.assertEqual(self.app.search('anything'),[])
    def test_browser_dispatch(self):
        with patch('personal_assistant.launch_browser',return_value={'message':'sent'}) as launch:
            self.app.execute(parse_intent('Open YouTube to Nexpo'))
            launch.assert_called_once_with('open','https://www.youtube.com/@Nexpo',None)
    def test_calendar_confirm_scoped(self):
        start = datetime.now().astimezone() + timedelta(days=1)
        with patch('personal_assistant.parse_event', return_value=('Laundry',start,start+timedelta(minutes=30))), patch('google_personal.create_event') as create:
            request = self.app.route('Add a reminder to my Google Calendar to check laundry tomorrow at 3 PM','a')
            self.assertEqual(request.action,'calendar_create')
            self.assertIn('confirm calendar event', self.app.execute(request,'a').text)
            create.assert_not_called()
            self.assertIsNone(self.app.route('yes','b'))
            self.assertIn('No pending',self.app.execute(Intent('calendar_confirm'),'b').text)
            self.assertIn('Added Laundry',self.app.execute(self.app.route('yes','a'),'a').text)
            create.assert_called_once()
            self.assertIsNone(self.app.route('yes','a'))
    def test_browser_follow_origin(self):
        with patch('personal_assistant.launch_browser',return_value={'url':'https://www.youtube.com/@Nexpo'}), patch('personal_assistant.BROWSER.request',return_value='Opened video.') as request:
            self.app.execute(parse_intent('Open YouTube to Nexpo'),'a')
            self.assertEqual(self.app.execute(parse_intent('Open the first video'),'a').text,'Opened video.')
            request.assert_called_once_with('video','1',None)
    def test_calendar_followup(self):
        with patch('google_personal.create_event') as create:
            self.assertIn('missing information',self.app.execute(self.app.route('Add a reminder to my Google Calendar to check laundry tomorrow','a'),'a').text)
            self.assertIsNone(self.app.route('at 3 PM','b'))
            intent=self.app.route('at 3 PM','a')
            self.assertEqual(intent.action,'calendar_create')
            self.assertIn('confirm calendar event',self.app.execute(intent,'a').text)
            create.assert_not_called()
    def test_calendar_cancel(self):
        start = datetime.now().astimezone()+timedelta(days=1)
        with patch('personal_assistant.parse_event', return_value=('Laundry',start,start+timedelta(minutes=30))), patch('google_personal.create_event') as create:
            self.app.execute(Intent('calendar_create','test'),'a')
            self.assertIn('cancelled',self.app.execute(self.app.route('no','a'),'a').text)
            create.assert_not_called()
    def test_google_dispatch(self):
        with patch('google_personal.emails',return_value=[{'subject':'Hello','from':'Sender','snippet':'Test'}]) as get:
            result=self.app.execute(Intent('email','is:unread','summary')); get.assert_called_once_with('is:unread')
            self.assertIn('Hello',result.text); self.assertTrue(result.evidence)
        with patch('google_personal.events',return_value=[{'start':'09:00','title':'Meeting','location':'Office'}]):
            self.assertIn('Meeting at Office',self.app.execute(Intent('calendar','today')).text)


class GoogleTests(unittest.TestCase):
    def test_event_date_parsing(self):
        now=datetime(2026,12,6,12,tzinfo=timezone.utc)
        for phrase in ('a reminder to my Google Calendar to check laundry tomorrow at 3 PM','a reminder on Google Calendar to check laundry tomorrow at 3 PM','check laundry to my calendar tomorrow at 15:00'):
            title,start,end=parse_event(phrase,now)
            self.assertEqual(title,'check laundry')
            self.assertEqual(start,datetime(2026,12,7,15,tzinfo=timezone.utc))
            self.assertEqual(end-start,timedelta(minutes=30))
        with self.assertRaises(ValueError): parse_event('Dentist tomorrow at 3',now)
        with self.assertRaises(ValueError): parse_event('Dentist today at 8 AM',now)
    def test_calendar_flexible_word_order(self):
        now=datetime(2026,12,6,12,tzinfo=timezone.utc)
        for phrase in ('a reminder for tomorrow at 3 PM to check laundry','a reminder at three p.m. tomorrow to check laundry','check laundry Monday, December 7 at 3 PM','check laundry 12/7 at 3 PM','a reminder on Google Calendar to check laundry December seventh at three PM'):
            with self.subTest(phrase=phrase):
                title,start,end=parse_event(phrase,now)
                self.assertEqual(title,'check laundry')
                self.assertEqual(start,datetime(2026,12,7,15,tzinfo=timezone.utc))
        with self.assertRaises(ValueError): parse_event('check laundry Tuesday, December 7 at 3 PM',now)
    def test_event_post(self):
        with patch('google_personal.session') as session:
            client=session.return_value.__enter__.return_value
            client.post.return_value.ok=True
            client.post.return_value.status_code=200
            client.post.return_value.json.return_value={'id':'abc','status':'confirmed'}
            self.assertEqual(google_personal.create_event('test','2026-12-07T15:00:00+00:00','2026-12-07T15:30:00+00:00','abc')['id'],'abc')
            body=client.post.call_args.kwargs['json']
            self.assertEqual(body['reminders']['overrides'],[{'method':'popup','minutes':0}])
            self.assertNotIn('attendees',body)
            session.assert_called_once_with((google_personal.CALENDAR_WRITE,))
    def test_calendar_period(self):
        with patch('google_personal.session'), patch('google_personal.get',return_value={'items':[]}) as get:
            google_personal.events('tomorrow',datetime(2026,12,6,12))
            self.assertTrue(get.call_args.kwargs['timeMin'].startswith('2026-12-07T00:00:00'))
            self.assertTrue(get.call_args.kwargs['timeMax'].startswith('2026-12-08T00:00:00'))
    def test_email_readonly(self):
        with patch('google_personal.session'), patch('google_personal.get',side_effect=[{'messages':[{'id':'a'}]}, {'payload':{'headers':[{'name':'Subject','value':'Hello'}]},'snippet':'Preview'}]) as get:
            self.assertEqual(google_personal.emails()[0]['subject'],'Hello')
            self.assertEqual(get.call_args.kwargs['format'],'metadata')
            self.assertEqual(google_personal.SCOPES, [google_personal.GMAIL_SCOPE, google_personal.CALENDAR_WRITE])
            self.assertTrue(google_personal.GMAIL_SCOPE.endswith('readonly'))

if __name__=='__main__': unittest.main()
