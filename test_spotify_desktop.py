import io
import json
import unittest
from unittest.mock import patch

import spotify_desktop as spotify


TRACK = "3QaPy1KgI7nu9FJEQUgn6h"
RESULT = {
    "title": "WILDFLOWER - song and lyrics by Billie Eilish | Spotify",
    "url": f"https://open.spotify.com/track/{TRACK}",
}


class SpotifyTest(unittest.TestCase):
    def test_hindi_spotify_requests(self):
        for text in (
            "Jarvis, Koi Se bajao Spotify se",
            "Jarvis, Koi said Bajao Spotify say",
            "Jarvis, Koisi Baja do on Spotify",
            "जार्विस, कोई सी बजाओ स्पॉटिफाई से।",
        ):
            with self.subTest(text=text):
                self.assertEqual(spotify.parse_spotify_request(text), ("play", "Koi Si by Afsana Khan"))
        self.assertEqual(spotify.parse_spotify_request("Spotify pe Kesariya chala do"), ("play", "Kesariya"))
        self.assertEqual(spotify.parse_spotify_request("स्पॉटिफाई पर केसरिया बजाओ।"), ("play", "केसरिया"))
        self.assertIsNone(spotify.parse_spotify_request("Koi Si mat bajao Spotify se"))
        self.assertIsNone(spotify.parse_spotify_request("Koi Si bajao YouTube pe"))

    def test_hindi_search_can_use_the_latin_catalog_title(self):
        item = {"id": TRACK, "name": "Kesariya", "artists": [{"name": "Arijit Singh"}]}
        with patch.object(spotify, "cli_call", side_effect=['{"tracks":[]}', json.dumps({"tracks": [item]})]) as search:
            self.assertEqual(spotify.cli_match(["spotify_player"], "केसरिया"), (TRACK, "Kesariya by Arijit Singh"))
        self.assertEqual(search.call_args_list[1].args[-1], "kesariya")

    def test_logged_hinglish_variants_resolve_to_the_same_track_query(self):
        for text in (
            "Jarvis play Koe Say from Spotify.",
            "Koi C Spotify Se Baj",
            "Goi C. Bajao Spotify said",
            "Coe C Spotify Sebajao",
            "Cohi music. Spotify say cohesi baja.",
        ):
            with self.subTest(text=text):
                self.assertEqual(spotify.parse_spotify_request(text), ("play", "Koi Si by Afsana Khan"))
        for text in ("Spotify say Koe Caja.", "Koi C baj", "Don't play Koi C Spotify se",
                     "Koi C mat bajao Spotify se"):
            with self.subTest(text=text):
                self.assertIsNone(spotify.parse_spotify_request(text))

    def test_spoken_request_matches_artist_with_a_typo(self):
        query = spotify.spotify_request("Jarvis, can you play Wildflower by Billie Eillish?")
        self.assertEqual(query, "Wildflower by Billie Eillish")
        self.assertEqual(spotify.track_match(query, [RESULT]), (TRACK, "WILDFLOWER by Billie Eilish"))

    def test_spoken_service_suffix_and_d4vd(self):
        self.assertEqual(spotify.parse_spotify_request(
            "Can you play My House Is Not a Home by David from Spotify?"),
            ("play", "My House Is Not a Home by d4vd"))
        self.assertEqual(spotify.parse_spotify_request("Play a song by David from Spotify please"),
                         ("play", "a song by David"))
        self.assertEqual(spotify.parse_spotify_request("Play Wildflower by Billie Eilish via Spotify"),
                         ("play", "Wildflower by Billie Eilish"))

    def test_track_specific_search_fallback(self):
        track = "0ssxoYXlw70MY4lh3JsI9q"
        item = {"id": track, "name": "My House Is Not A Home", "artists": [{"name": "d4vd"}]}
        with patch.object(spotify, "cli_call", side_effect=[None, None, json.dumps(item)]) as cli:
            self.assertEqual(spotify.cli_match(["spotify_player"], "My House Is Not a Home by d4vd"),
                             (track, "My House Is Not A Home by d4vd"))
        self.assertEqual(cli.call_args_list[2].args,
                         (["spotify_player"], "get", "item", "track", "--name=My House Is Not a Home d4vd"))
        with patch.object(spotify, "cli_call", side_effect=[None, None, json.dumps(item)]):
            self.assertIsNone(spotify.cli_match(["spotify_player"], "My House Is Not a Home by another artist"))

    def test_bilingual_title_and_spoken_artist(self):
        result = {"url": RESULT["url"], "title": "八方來財(Stacks from All Sides) - song and lyrics by 攬佬SKAI ISYOURGOD"}
        query = "Stacks from All Sides by Sky is Your God"
        self.assertEqual(spotify.track_match(query, [result]),
                         (TRACK, "八方來財(Stacks from All Sides) by 攬佬SKAI ISYOURGOD"))
        self.assertIsNone(spotify.track_match("Stacks from All Sides by Billie Eilish", [result]))
        self.assertIsNone(spotify.track_match(query, [{**result, "title": result["title"].replace("Sides)", "Sides) - Slowed")}]))
        self.assertIsNotNone(spotify.track_match("Stacks from All Sides", [result]))

    def test_title_only_retry_validates_original_artist(self):
        query = "Stacks from All Sides by Sky is Your God"
        item = {"id": TRACK, "name": "八方來財(Stacks from All Sides)", "artists": [{"name": "攬佬SKAI ISYOURGOD"}]}
        with patch.object(spotify, "cli_call", side_effect=['{"tracks": []}', json.dumps({"tracks": [item]})]) as cli:
            self.assertEqual(spotify.cli_match(["spotify_player"], query)[0], TRACK)
        self.assertEqual(cli.call_args_list[1].args, (["spotify_player"], "search", "--", "Stacks from All Sides"))
        with patch.object(spotify, "cli_call", side_effect=[None, json.dumps({"tracks": [item]}), None]):
            self.assertIsNone(spotify.cli_match(["spotify_player"], "Stacks from All Sides by Billie Eilish"))

    def test_cli_error_reports_reason_without_token(self):
        import subprocess
        result = subprocess.CompletedProcess([], 1, "", "HTTP 403 Forbidden; Bearer secret-test-token")
        with (patch.object(spotify.subprocess, "run", return_value=result),
              self.assertLogs(spotify.LOG, level="WARNING") as logs):
            self.assertIsNone(spotify.cli_call(["spotify_player"], "search", "test"))
        self.assertIn("403 Forbidden", logs.output[0])
        self.assertNotIn("secret-test-token", logs.output[0])

    def test_non_spotify_actions_and_impostor_urls_are_ignored(self):
        self.assertIsNone(spotify.spotify_request("Play Wildflower by Billie Eilish on YouTube"))
        self.assertIsNone(spotify.spotify_request("Play a game of chess"))
        fake = {**RESULT, "url": "https://example.com/track/" + TRACK}
        self.assertIsNone(spotify.track_match("Wildflower by Billie Eilish", [fake]))
        self.assertIsNone(spotify.track_match("Wildflower by Tom Petty", [RESULT]))

    def test_opens_confirmed_spotify_track(self):
        status = "{'mpris:trackid': <'/com/spotify/track/" + TRACK + "'>, 'PlaybackStatus': <'Playing'>}"
        with (patch.object(spotify, "search_web", return_value=[RESULT]),
              patch.object(spotify, "spotify_bus", side_effect=["()", status]) as bus,
              patch.object(spotify, "launch_spotify") as launch):
            self.assertEqual(spotify.play_spotify("Wildflower by Billie Eilish"),
                             ("Playing WILDFLOWER by Billie Eilish on Spotify.", True))
        self.assertEqual(bus.call_args_list[0].args, (spotify.PLAYER + ".OpenUri", "spotify:track:" + TRACK))
        launch.assert_not_called()

    def test_fallback_opens_search_without_claiming_playback(self):
        with (patch.object(spotify, "search_web", side_effect=OSError),
              patch.object(spotify, "catalog_match", return_value=None),
              patch.object(spotify, "launch_spotify", return_value=True) as launch):
            outcome = spotify.play_spotify("Wildflower by Billie Eilish")
        self.assertEqual(outcome, ("I sent Spotify a search request for Wildflower by Billie Eilish, but couldn't verify that it opened or played a song.", False))
        launch.assert_called_once_with("spotify:search:Wildflower%20by%20Billie%20Eilish")

    def test_catalog_fallback_resolves_a_track_without_spotify_credentials(self):
        response = io.BytesIO(json.dumps([{"spotify_track_ids": [TRACK]}]).encode())
        with patch.object(spotify.OPENER, "open", return_value=response) as request:
            self.assertEqual(spotify.catalog_match("Wildflower BY Billie Eilish"), (TRACK, "Wildflower by Billie Eilish"))
        payload = json.loads(request.call_args.args[0].data)
        self.assertEqual(payload[0]["artist_name"], "Billie Eilish")

    def test_canceled_request_never_opens_player(self):
        with patch.object(spotify, "spotify_bus") as bus:
            self.assertEqual(spotify.play_spotify(RESULT["url"], lambda: False), ("", False))
        bus.assert_not_called()

    def test_authorized_cli_plays_on_active_connect_device(self):
        search = json.dumps({"tracks": [{"id": TRACK, "name": "WILDFLOWER", "artists": [{"name": "Billie Eilish"}]}]})
        state = json.dumps({"is_playing": True, "item": {"id": TRACK}, "device": {"name": "iPhone"}})
        command = ["spotify_player", "-o", "enable_streaming=Never"]
        with (patch.object(spotify, "CLI_AUTH") as auth,
              patch.object(spotify, "cli_args", return_value=command),
              patch.object(spotify, "cli_call", side_effect=[search, "", state]) as cli,
              patch.object(spotify, "search_web") as web,
              patch.object(spotify, "spotify_bus") as bus):
            auth.is_file.return_value = True
            self.assertEqual(spotify.play_spotify("Wildflower by Billie Eillish"),
                             ("Playing WILDFLOWER by Billie Eilish on Spotify.", True))
        self.assertEqual(cli.call_args_list[1].args, (command, "playback", "start", "track", "--id", TRACK))
        web.assert_not_called()
        bus.assert_not_called()

    def test_open_and_play_commands_are_distinct(self):
        self.assertEqual(spotify.parse_spotify_request("Hey Jarvis, open Wildflower by Billie Eilish on Spotify"),
                         ("open", "Wildflower by Billie Eilish"))
        self.assertEqual(spotify.parse_spotify_request("Play Wildflower on Spotify"), ("play", "Wildflower"))
        self.assertEqual(spotify.parse_spotify_request("Open " + RESULT["url"]), ("open", RESULT["url"]))
        self.assertIsNone(spotify.parse_spotify_request("Open the browser"))

    def test_natural_spoken_play_commands(self):
        for phrase in (
            "Hey Jarvis. Play Wildflower by Billie Eilish.",
            "Jarvis, can you play me Wildflower by Billie Eilish on Spotify?",
            "Open Spotify and play Wildflower by Billie Eilish",
            "Open Wildflower by Billie Eilish on Spotify and play it",
            "Play the song called Wildflower by Billie Eilish for me",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(spotify.parse_spotify_request(phrase), ("play", "Wildflower by Billie Eilish"))
        self.assertIsNone(spotify.parse_spotify_request("Open Spotify and play chess on YouTube"))

    def test_unverified_desktop_handoff_is_not_claimed_as_success(self):
        with (patch.object(spotify.CLI_AUTH.__class__, "is_file", return_value=False),
              patch.object(spotify, "spotify_bus", return_value="()"),
              patch.object(spotify, "launch_spotify", return_value=True),
              patch.object(spotify, "await_track", return_value=False)):
            message, quiet = spotify.play_spotify(RESULT["url"])
        self.assertIn("couldn't confirm", message)
        self.assertFalse(quiet)

    def test_open_only_does_not_start_playback(self):
        with (patch.object(spotify, "launch_spotify", return_value=True) as launch,
              patch.object(spotify, "spotify_bus") as bus,
              patch.object(spotify, "cli_call") as cli):
            message, quiet = spotify.play_spotify(RESULT["url"], open_only=True)
        self.assertIn("request to open", message)
        self.assertFalse(quiet)
        launch.assert_called_once_with("spotify:track:" + TRACK)
        cli.assert_not_called()
        bus.assert_not_called()

    def test_delayed_connect_confirmation_is_retried(self):
        with (patch.object(spotify, "cli_playing", side_effect=[False, True]) as state,
              patch.object(spotify.time, "sleep")):
            self.assertTrue(spotify.await_cli_track(["spotify_player"], TRACK, lambda: True))
        self.assertEqual(state.call_count, 2)

    def test_inactive_desktop_device_is_connected_then_track_retried(self):
        device = {"id": "desktop123", "name": "Computer", "type": "Computer", "is_active": False}
        with (patch.object(spotify.CLI_AUTH.__class__, "is_file", return_value=True),
              patch.object(spotify, "cli_args", return_value=["spotify_player"]),
              patch.dict(spotify.os.environ, {"JARVIS_SPOTIFY_DEVICE": ""}),
              patch.object(spotify, "cli_devices", return_value=[device]),
              patch.object(spotify, "cli_call", side_effect=[None, "", ""]) as cli,
              patch.object(spotify, "await_cli_track", return_value=True)):
            self.assertEqual(spotify.play_spotify(RESULT["url"]), ("Playing the requested track on Spotify.", True))
        self.assertEqual(cli.call_args_list[1].args, (["spotify_player"], "connect", "--id", "desktop123"))
        self.assertEqual(cli.call_args_list[2].args, (["spotify_player"], "playback", "start", "track", "--id", TRACK))

    def test_active_phone_is_not_silently_transferred_to_desktop(self):
        devices = [{"id": "phone", "is_active": True, "type": "Smartphone"},
                   {"id": "pc", "is_active": False, "type": "Computer", "name": "My PC"}]
        self.assertIsNone(spotify.choose_device(devices))
        self.assertEqual(spotify.choose_device(devices, "my pc"), devices[1])

    def test_launch_falls_back_to_uri_handler(self):
        def which(name):
            return "/usr/bin/" + name if name in ("spotify", "xdg-open") else None
        with (patch.object(spotify.shutil, "which", side_effect=which),
              patch.object(spotify.subprocess, "Popen") as popen):
            popen.return_value.wait.side_effect = [1, 0]
            self.assertTrue(spotify.launch_spotify("spotify:track:" + TRACK))
        self.assertEqual(popen.call_args_list[-1].args[0], ["/usr/bin/xdg-open", "spotify:track:" + TRACK])


if __name__ == "__main__":
    unittest.main()
