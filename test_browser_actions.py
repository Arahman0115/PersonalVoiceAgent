import json
import threading
import time
import unittest
from unittest.mock import patch
from browser_actions import BrowserActions
from personal_assistant import Intent, PersonalAssistant, parse_intent


class BrowserTests(unittest.TestCase):
    def test_voice_navigation(self):
        for phrase,expected in [
            ('Open the first video', Intent('browser_follow','1','video')),
            ('Can you play the second video?', Intent('browser_follow','2','video_play')),
            ('Click the third result', Intent('browser_follow','3','result')),
            ('Open the 4th link', Intent('browser_follow','4','link')),
            ('Click the link called About', Intent('browser_follow','About','label')),
            ('Scroll down', Intent('browser_follow','','down')),
            ('Go back', Intent('browser_follow','','back')),
        ]:
            with self.subTest(phrase=phrase): self.assertEqual(parse_intent(phrase),expected)
        self.assertIsNone(parse_intent('Explain how to open the first video'))
        self.assertIsNone(parse_intent('Play Wildflower by Billie Eilish'))

    def test_scroll_phrases_without_context(self):
        for phrase, direction in [
            ('Scroll up','up'), ('scrollup','up'), ('Scroll back up','up'),
            ('Scroll up the page','up'), ('Can you scroll up a little bit?','up'),
            ('Jarvis, scroll the current page up','up'), ('Scroll down','down'),
            ('Scroll down the webpage','down'), ('Scroll backward','up'),
            ('Scroll forward','down'), ('Scroll down a bit','down'),
        ]:
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_intent(phrase),Intent('browser_follow','',direction))
        for phrase in ('I scrolled up','How do I scroll up?','Scroll up and explain this'):
            self.assertIsNone(parse_intent(phrase))

    def test_video_title_phrases(self):
        for phrase in ('Open the video called The Darkest Corners',
                       'Play the video titled The Darkest Corners on YouTube',
                       'Can you watch the video named The Darkest Corners?'):
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_intent(phrase), Intent('browser_follow','The Darkest Corners','video_title' if phrase.startswith('Open') else 'video_title_play'))
        for phrase,title in (('Play The Darkest Corners video','Darkest Corners'),
                             ('Play the video The Darkest Corners','The Darkest Corners')):
            self.assertEqual(parse_intent(phrase), Intent('browser_follow', title, 'video_title_play'))
        self.assertEqual(parse_intent('Open up YouTube search for Nexpo'), Intent('browser_search', 'Nexpo', 'youtube'))

    def test_video_title_context(self):
        app=PersonalAssistant()
        with (patch('personal_assistant.BROWSER.live_origin',return_value='https://www.youtube.com'),
              patch('personal_assistant.BROWSER.foreground_origin',return_value='https://www.youtube.com')):
            for phrase in ('Open The Darkest Corners','Play The Darkest Corners','Watch The Darkest Corners'):
                expected=Intent('browser_follow','The Darkest Corners','video_title' if phrase.startswith('Open') else 'video_title_play')
                self.assertEqual(app.route(phrase,'a'),expected)
                self.assertEqual(app.route(phrase,'brand-new-conversation'),expected)
                self.assertEqual(app.route(phrase,None),expected)
            self.assertEqual(app.route('Play The Darkest Corners on YouTube'),
                             Intent('browser_follow', 'The Darkest Corners', 'video_title_play'))
            for phrase in ('Play Wildflower by Billie Eilish','Play Wildflower on Spotify','Play the song Wildflower','Open the terminal','Look at my current page'):
                self.assertIsNone(app.route(phrase,'a'))
        with (patch('personal_assistant.BROWSER.live_origin',return_value='https://github.com'),
              patch('personal_assistant.BROWSER.foreground_origin',return_value='https://github.com')):
            self.assertIsNone(app.route('Play The Darkest Corners','a'))
        with (patch('personal_assistant.BROWSER.live_origin',return_value=None),
              patch('personal_assistant.BROWSER.foreground_origin',return_value=None)):
            self.assertIsNone(app.route('Play The Darkest Corners','a'))
            self.assertEqual(app.route('Open the second video','a'),Intent('browser_follow','2','video'))

    def test_named_playback_at_startup_uses_the_browser_without_chat_history(self):
        app = PersonalAssistant()
        title = 'the 20 impossible mysteries that happened right here on earth'
        with (patch('personal_assistant.BROWSER.live_origin', return_value=None),
              patch('personal_assistant.BROWSER.foreground_origin', return_value='https://www.youtube.com') as foreground):
            self.assertEqual(app.route('Play ' + title), Intent('browser_follow', title, 'video_title_play'))
            foreground.assert_not_called()
            self.assertEqual(app.route('Play Darkest Corners'), Intent('browser_follow', 'Darkest Corners', 'video_title_play'))
            foreground.assert_called_once()
            self.assertIsNone(app.route('Play ' + title, browser_context=False))

    def test_foreground_lookup_waits_for_a_new_report(self):
        browser = BrowserActions()
        browser.claim(None, active_origin='https://example.com', browser_connected=True)
        browser.active_seen -= 1
        waiting = threading.Event()
        wait_for = browser.condition.wait_for

        def signal_wait(*args, **kwargs):
            waiting.set()
            return wait_for(*args, **kwargs)

        result = []
        thread = threading.Thread(target=lambda: result.append(browser.foreground_origin(timeout=1)))
        with patch.object(browser.condition, "wait_for", side_effect=signal_wait):
            thread.start()
            self.assertTrue(waiting.wait(1))
            browser.claim(None, active_origin='https://www.youtube.com', browser_connected=True)
            thread.join(1)
        self.assertEqual(result, ['https://www.youtube.com'])

    def test_fullscreen_commands_and_silence(self):
        from browser_actions import quiet_browser_result
        for phrase, action in [('Fullscreen video','media_fullscreen'), ('Full screen video','media_fullscreen'),
                               ('No, you change you make it full screen','media_fullscreen'),
                ('Can you make the video fullscreen?','media_fullscreen'), ('Jarvis, fullscreen this video','media_fullscreen'),
                ('Exit fullscreen','media_fullscreen_exit'), ('Exit full screen mode','media_fullscreen_exit'),
                ('Unfullscreen the video','media_fullscreen_exit')]:
            with self.subTest(phrase=phrase):
                intent=Intent('browser_follow','',action)
                self.assertEqual(parse_intent(phrase),intent)
                self.assertEqual(PersonalAssistant().route(phrase,'new'),intent)
                self.assertTrue(quiet_browser_result(intent,'Video is fullscreen.' if action=='media_fullscreen' else 'Exited video fullscreen.'))
                self.assertFalse(quiet_browser_result(intent,'Could not fullscreen the video.'))
        self.assertIsNone(parse_intent('How do I fullscreen video?'))

    def test_fullscreen_key_requires_current_youtube_job_and_is_single_use(self):
        browser = BrowserActions()
        origin = 'https://www.youtube.com'
        browser.job = {'id':'job', 'action':'media_fullscreen', 'value':'', 'origin':None,
                       'expires':time.monotonic()+10, 'claimed':False, 'result':None}
        with patch('browser_actions.activate_focused_fullscreen_button', return_value=True) as press:
            self.assertFalse(browser.activate_fullscreen('job'))
            self.assertIsNotNone(browser.claim(origin, active_origin=origin, browser_connected=True))
            self.assertFalse(browser.activate_fullscreen('wrong-job'))
            browser.claim('https://example.org', active_origin='https://example.org', browser_connected=True)
            self.assertFalse(browser.activate_fullscreen('job'))
            browser.claim(origin, active_origin=origin, browser_connected=True)
            self.assertTrue(browser.activate_fullscreen('job'))
            self.assertFalse(browser.activate_fullscreen('job'))
            press.assert_called_once_with()

    def test_media_controls(self):
        for phrase,value,action in [
            ('Play the video','','media_play'), ('Pause the video','','media_pause'),
            ('Mute the video','','media_mute'), ('Unmute the video','','media_unmute'),
            ('Set video volume to thirty five percent','35','media_volume'),
            ('Set the video volume to 101 percent','','media_volume_help'),
            ('Turn the video volume down','-10','media_volume_delta'),
            ('Rewind the video 20 seconds','-20','media_seek'),
            ('Restart the video','','media_restart'),
            ('Scroll forward','','down'), ('Scroll backwards','','up'),
            ('Navigate back a page','','back'), ('Go forward','','forward'),
        ]:
            with self.subTest(phrase=phrase): self.assertEqual(parse_intent(phrase),Intent('browser_follow',value,action))
        app=PersonalAssistant()
        for phrase,value,action in [('Pause','','media_pause'),('Play it','','media_play'),('Set volume to 50%','50','media_volume'),('Turn it up','10','media_volume_delta'),('Fast forward 15 seconds','15','media_seek'),('Rewind','-10','media_seek')]:
            with self.subTest(phrase=phrase):
                self.assertEqual(app.route(phrase,'yt'),Intent('browser_follow',value,action))
                self.assertEqual(app.route(phrase,'other'),Intent('browser_follow',value,action))
        for phrase in ('Play Wildflower by Billie Eilish','Play music on Spotify','Set system volume to 20 percent','Pause Spotify'):
            self.assertIsNone(app.route(phrase,'yt'))
        self.assertIsNone(parse_intent('How do I pause the video?'))

    def test_volume_without_conversation_context(self):
        for phrase,value,action in [
            ('Turn up the volume','10','media_volume_delta'),
            ("Turn up YouTube's volume",'10','media_volume_delta'),
            ('Can you turn the volume up on YouTube?','10','media_volume_delta'),
            ('Increase the volume by twenty percent','20','media_volume_delta'),
            ('Turn the sound down a little','-10','media_volume_delta'),
            ('Make YouTube louder','10','media_volume_delta'),
            ('Turn up YouTube volume to 80 percent','80','media_volume'),
            ('Set the volume to one hundred percent','100','media_volume'),
            ('Turn it up on YouTube','10','media_volume_delta'),
            ('Turn volume up 20 percent','20','media_volume_delta'),
            ('Turn down the YouTube video volume','-10','media_volume_delta'),
            ('Turn the volume of the video down','-10','media_volume_delta'),
            ('Turn up the volume on this video','10','media_volume_delta'),
            ('Turn the YouTube video down','-10','media_volume_delta'),
            ('Turn up the YouTube video','10','media_volume_delta'),
            ('What is the video volume','','media_volume_status'),
        ]:
            with self.subTest(phrase=phrase): self.assertEqual(parse_intent(phrase),Intent('browser_follow',value,action))
        for phrase in ('Turn up Spotify volume','Turn up the computer volume','Turn down system volume','How do I turn up the volume?'):
            self.assertIsNone(parse_intent(phrase))
        self.assertEqual(parse_intent('Set volume to 120 percent').extra,'media_volume_help')
        self.assertEqual(json.loads(parse_intent('Turn up the volume on the Nexpo tab').value),{'action':'media_volume_delta','target':'Nexpo','value':'10'})

    def test_seek_without_conversation_context(self):
        for phrase,value in [('Skip forward','10'),('Skip forward 30 seconds','30'),
            ('Can you skip ahead thirty five seconds?','35'),('Fast forward a minute','60'),
            ('Skip backwards by 15 secs','-15'),('Go back 20 seconds','-20'),
            ('Jump forward half a minute','30'),('Skip 30 seconds','30'),
            ('Fast-forward the video by 30 seconds','30'),('Skip forward 30 seconds in the video','30')]:
            with self.subTest(phrase=phrase): self.assertEqual(parse_intent(phrase),Intent('browser_follow',value,'media_seek'))
        self.assertEqual(parse_intent('Go forward'),Intent('browser_follow','','forward'))
        self.assertEqual(parse_intent('Go back'),Intent('browser_follow','','back'))
        self.assertIsNone(parse_intent('Skip forward on Spotify'))
        self.assertIsNone(parse_intent('Explain how to skip forward'))

    def test_multi_tab_commands(self):
        for phrase,action in [('Switch to Nexpo','tab_switch'),('Open tab #4','tab_switch'),
                              ('Open tab number four','tab_switch'),('Switch to the previous tab','tab_previous'),
                              ('What tabs do I have open?','tab_list'),('Close this tab','tab_close'),
                              ('Open this in a new tab','tab_duplicate')]:
            with self.subTest(phrase=phrase): self.assertEqual(parse_intent(phrase).extra,action)
        self.assertEqual(parse_intent('Jarvis, open tab #4.').value,'4')
        self.assertEqual(parse_intent('Switch to Nexpo tab').value,'Nexpo')
        self.assertEqual(json.loads(parse_intent('Pause the other video').value),{'action':'media_pause','target':'other'})
        self.assertEqual(json.loads(parse_intent('Mute all YouTube tabs').value),{'action':'media_mute','youtube':True})
        self.assertEqual(json.loads(parse_intent('Skip forward 30 seconds on the Nexpo tab').value),{'action':'media_seek','target':'Nexpo','value':'30'})
        self.assertEqual(json.loads(parse_intent('Open the first video in a new tab').value),{'action':'video','value':'1'})
        self.assertEqual(parse_intent('Go to YouTube').action,'browser_open')
        self.assertEqual(parse_intent('Play the second video').extra,'video_play')
        self.assertEqual(parse_intent('Open the second video').extra,'video')
        self.assertIsNone(parse_intent('Play a song on Spotify'))

    def test_tab_commands_without_any_conversation(self):
        app=PersonalAssistant()
        for phrase,action,value in [
            ('Switch tabs','tab_next',''),('Next tab','tab_next',''),
            ('Switch to the previous tab','tab_previous',''),('Switch to the tab on the left','tab_adjacent_previous',''),
            ('Switch to the tab called Nexpo','tab_switch','Nexpo'),('Switch tabs to Nexpo','tab_switch','Nexpo'),
            ('Switch to the second tab','tab_switch','second'),('Switch to tab 2','tab_switch','2'),
            ('List all my open browser tabs','tab_list',''),('What browser tabs are currently open?','tab_list',''),
            ('What tab am I on?','tab_current','')]:
            with self.subTest(phrase=phrase):
                self.assertEqual(app.route(phrase,None),Intent('browser_follow',value,action))
                self.assertEqual(app.route(phrase,'new'),Intent('browser_follow',value,action))

    def test_live_browser_context_expires_and_changes(self):
        b=BrowserActions()
        self.assertIsNone(b.live_origin())
        b.claim('https://www.youtube.com',active_origin='https://www.youtube.com',browser_connected=True)
        self.assertEqual(b.live_origin(),'https://www.youtube.com')
        b.claim('https://github.com',active_origin='https://github.com',browser_connected=True)
        self.assertEqual(b.live_origin(),'https://github.com')
        b.active_seen-=6
        self.assertIsNone(b.live_origin())
        b.claim(None,active_origin=None,browser_connected=True)
        self.assertIsNone(b.live_origin())
        b.job={'origin':None,'claimed':False,'expires':time.monotonic()+1,'id':'t','action':'tab_list','value':'','result':None}
        self.assertEqual(b.claim(None,browser_connected=True)['action'],'tab_list')
        b.finish('t','Switched to Nexpo.',active_origin='https://www.youtube.com')
        self.assertEqual(b.live_origin(),'https://www.youtube.com')

    def test_silent_browser_success_only(self):
        from browser_actions import quiet_browser_result
        for phrase,message in [('Open YouTube','Sent https://www.youtube.com/ to your default browser.'),('Search YouTube for Nexpo','Sent a search for Nexpo to your default browser.'),('Search YouTube for Python tutorials','Sent a search for Python tutorials to your default browser.'),('Open the first video','Opened Example in the browser.'),('Play the second video','Playing the video.'),('Play the video','The video is already playing.')]:
            intent=parse_intent(phrase)
            self.assertTrue(quiet_browser_result(intent,message),phrase)
            self.assertFalse(quiet_browser_result(intent,'The browser blocked playback.'),phrase)
        self.assertTrue(quiet_browser_result(parse_intent('Open Reddit'),'Sent https://www.reddit.com/ to your default browser.'))

    def test_all_browser_acknowledgements_are_quiet(self):
        from browser_actions import quiet_browser_result
        cases = [
            ('browser_open', 'https://example.org', '', 'Sent https://example.org to your default browser.'),
            ('browser_search', 'python', '', 'Sent a search for python to your default browser.'),
            ('browser_follow', '1', 'video', 'Opened the video.'),
            ('browser_follow', '2', 'link', 'Opened About us in the browser.'),
            ('browser_follow', 'About', 'label', 'Opened About in the browser.'),
            ('browser_follow', '', 'down', 'Scrolled down.'),
            ('browser_follow', '', 'up', 'The page did not scroll further.'),
            ('browser_follow', '', 'back', 'Requested the previous page.'),
            ('browser_follow', '', 'forward', 'Requested the next page in browser history.'),
            ('browser_follow', '', 'media_pause', 'Paused the video.'),
            ('browser_follow', '', 'media_mute', 'Muted the video.'),
            ('browser_follow', '', 'media_unmute', 'Unmuted the video.'),
            ('browser_follow', '35', 'media_volume', 'Video volume is 35 percent.'),
            ('browser_follow', '10', 'media_volume_delta', 'Video volume is 100 percent.'),
            ('browser_follow', '', 'tab_close', 'Closed the active tab.'),
            ('browser_follow', '', 'tab_duplicate', 'Opened the current page in a new tab.'),
            ('browser_follow', 'Nexpo', 'tab_switch', 'Switched to Nexpo.'),
            ('browser_follow', '', 'tab_previous', 'Switched to YouTube.'),
            ('browser_follow', '{"action":"video","value":"1"}', 'tab_new', 'Opened Example in the browser.'),
            ('browser_follow', '{"action":"media_pause","target":"other"}', 'tab_target', 'Paused the video.'),
            ('browser_follow', '{"action":"media_seek","target":"Nexpo","value":"30"}', 'tab_target', 'Skipped forward 30 seconds. Video position is now 50 seconds.'),
            ('browser_follow', '{}', 'tab_all', 'Completed 2 of 2 authorized tab actions.'),
        ]
        for action,value,extra,message in cases:
            with self.subTest(extra=extra,message=message):
                self.assertTrue(quiet_browser_result(Intent(action,value,extra),message))
                self.assertFalse(quiet_browser_result(Intent(action,value,extra),'No authorized browser tab responded.'))

    def test_speech_preserved_for_failures_questions_and_other_tools(self):
        from browser_actions import quiet_browser_result
        for extra,message in [
            ('video_play','Opened the video, but could not confirm playback. Try saying play the video when it loads.'),
            ('media_play','The browser blocked playback.'),
            ('tab_switch','Multiple authorized tabs match. Say a more specific title.'),
            ('tab_all','Completed 1 of 2 authorized tab actions. Some tabs had no player or could not be controlled.'),
            ('tab_all','Completed 0 of 0 authorized tab actions.'),
            ('tab_list','Authorized open tabs: 1. Nexpo.'),
            ('media_volume_help','Choose a volume from zero to one hundred percent.'),
        ]:
            self.assertFalse(quiet_browser_result(Intent('browser_follow','',extra),message),message)
        for action in ('calendar_create','calendar_confirm','calendar','email','remind','remember','files'):
            self.assertFalse(quiet_browser_result(Intent(action),'Paused the video.'))
        self.assertFalse(quiet_browser_result(None,'Scrolled down.'))

    def test_native_orb_does_not_synthesize_success(self):
        import server
        for phrase,message in [('Open YouTube to Nexpo','Sent https://www.youtube.com/@Nexpo to your default browser.'),('Open the first video','Opened the video.'),('Scroll down','Scrolled down.'),('Pause the video','Paused the video.')]:
            with self.subTest(phrase=phrase), patch.object(server,'SCREEN_CAPTURE') as capture, patch.object(server,'CHAT_HISTORY') as history, patch.object(server,'personal_answer',return_value=message), patch.object(server,'voice_catalog') as voices, patch.object(server,'VOICES') as tts:
                capture.active.return_value=True
                history.start_turn.return_value=('turn',[])
                server.speak_screen_reply('session',phrase,lambda *args:None)
                history.finish_turn.assert_called_once_with('turn',message)
                voices.assert_not_called()
                tts.synthesize.assert_not_called()

    def test_confirmed_video_playback_puts_the_orb_in_standby(self):
        import base64
        from unittest.mock import Mock
        import server
        from screen_capture import ScreenCapture

        for phrase, ack, expected_state in (
            ("Play the video", "Playing the video.", "standby"),
            ("Play the video", "The browser blocked playback.", "followup"),
            ("Jarvis, pause the video", "Paused the video.", "followup"),
            ("Jarvis, exit fullscreen", "Exited video fullscreen.", "followup"),
        ):
            with self.subTest(phrase=phrase, ack=ack):
                capture = ScreenCapture()
                capture.update("session", "capturing", live=True)
                report = Mock()
                with (patch.object(server, "SCREEN_CAPTURE", capture),
                      patch.object(server, "CHAT_HISTORY") as history,
                      patch.object(server, "personal_answer", return_value=ack),
                      patch.object(server, "voice_catalog", return_value=[])):
                    history.start_turn.return_value = (1, [])
                    capture.finish_voice("session", base64.b64encode(b"audio"),
                                         lambda _: phrase, server.speak_screen_reply, report, followup=True)
                self.assertEqual(report.call_args.args[1], expected_state)
                self.assertEqual(capture.active("session"), expected_state != "standby")

    def test_web_console_quiet_before_text(self):
        import io
        from unittest.mock import MagicMock
        import server
        for phrase,message,quiet in [('Scroll down','Scrolled down.',True),('Open the first video','Opened the video.',True),('Play the video','The browser blocked playback.',False),('What’s my schedule tomorrow?','Your schedule is clear.',False)]:
            with self.subTest(phrase=phrase), patch.object(server,'CHAT_HISTORY'), patch.object(server,'personal_answer',return_value=message):
                handler=MagicMock(); handler.wfile=io.BytesIO()
                server.Handler.stream_chat(handler,'turn',None,personal=parse_intent(phrase),conversation='session')
                events=[json.loads(line) for line in handler.wfile.getvalue().splitlines()]
                self.assertEqual(any(e.get('quiet') for e in events),quiet)
                if quiet: self.assertLess(events.index({'quiet':True}),events.index({'text':message}))
                self.assertIn({'done':True},events)

    def test_origin_bound_single_claim_and_ack(self):
        b=BrowserActions(); result=[]
        t=threading.Thread(target=lambda: result.append(b.request('video','1','https://www.youtube.com')), daemon=True)
        t.start()
        deadline=time.monotonic()+1
        while b.job is None and time.monotonic()<deadline: time.sleep(.001)
        self.assertIsNotNone(b.job)
        self.assertFalse(b.authorize('Bearer bad'))
        self.assertTrue(b.authorize('Bearer '+b.token))
        self.assertIsNone(b.claim('https://example.com'))
        self.assertIsNone(b.claim(None))
        job=b.claim('https://www.youtube.com'); self.assertEqual(job['value'],'1')
        self.assertIsNone(b.claim('https://www.youtube.com'))
        b.finish('other-id','Wrong')
        b.finish(job['id'],'Opened a video.')
        t.join(1); self.assertEqual(result,['Opened a video.'])
        self.assertIsNone(b.job)

    def test_unauthorized_origin(self):
        b=BrowserActions()
        b.job={'origin':None,'claimed':False,'expires':time.monotonic()+1,'id':'a','action':'link','value':'1','result':None}
        self.assertIsNone(b.claim('http://example.com'))
        self.assertIsNone(b.claim(None))
        self.assertIsNotNone(b.claim('https://example.com'))

if __name__=='__main__': unittest.main()
