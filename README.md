# JARVIS Voice Console

A local voice assistant for this Linux desktop. Qwen3 8B is the default conversation model because it is the largest general-purpose model in the installed Ollama cache. Settings offers the installed Qwen3 4B for lower CPU latency and memory use. Ollama handles GPU detection. Parakeet and Kokoro run on the CPU.

The console is intended for a trusted local desktop session. Keep it on loopback and keep authentication files, local history and logs out of version control.

## Threadline project context

The optional read-only Threadline integration uses a locally installed MCP
package. To enable it, set both variables before starting JARVIS:

```sh
export THREADLINE_MCP_DIR="$HOME/path/to/threadline-mcp"
export THREADLINE_USER_EMAIL="you@example.com"
```

Use an account that has access to the workspace. Try asking “What are the
incomplete deliverables for this project?”

## Start

From the project directory, run:

```sh
./setup.sh
```

The first run installs the isolated Python speech runtime and downloads the Kokoro 1.0 ONNX release (about 350 MB). JARVIS uses the Parakeet model already cached by OpenWhispr. The OpenWhispr app can stay closed.

To add Phonon 31M and Qwen3-TTS 0.6B, run:

```sh
./setup.sh --voices
```

This downloads Phonon and its English voice catalog, plus about 2.5 GB of Qwen weights and the PyTorch runtime. Phonon runs on the CPU. Qwen3-TTS uses CUDA if at least 3 GiB is free when the voice model loads. Otherwise it uses the CPU, where it can take longer to reply. If Ollama is occupying most of the GPU, the Qwen3 4B conversation model can free memory for speech. Restart JARVIS after switching the conversation model if you want Qwen3-TTS to check GPU memory again.

If Ollama is not running, start it in another terminal with `ollama serve`. Then run:

```sh
./run.sh
```

Open the URL printed by the launcher. It defaults to **http://127.0.0.1:8766** and picks a free port if that one is busy. Use `./run.sh --port 8770` to choose a specific port. The app can also start in text-only mode before the speech setup completes.

To launch the orb from a desktop shortcut, set its command to the absolute path to `run.sh` followed by `--desktop-launch`, and set `Terminal=false`. Right-click the orb and choose **Open JARVIS** to open the web console.

## Talk to JARVIS

Click the microphone to record, then click again to send. You can also hold **Space** outside the message field and controls, then release to send. Press **Esc** to cancel the turn or stop playback. Typed messages use the same conversation context. In **Settings → Voice**, choose an engine and voice from the grouped picker. **Preview voice** uses the selected voice without starting a conversation. Hugh from Phonon is the default when installed, and a voice you select also applies to the desktop orb.

For coding practice, ask **Look at this LeetCode problem and give me a hint**. JARVIS offers one hint at a time and explains the approach out loud. Code blocks stay in chat. In a text-only orb conversation about a coding exercise, requests to implement or review code can use the installed Qwen2.5-Coder 7B. You can also select it in the web console's model picker. Screen questions use the vision model.

The browser needs microphone permission. Ollama and the voice engines run locally. Audio is processed in memory. Chat transcripts and source links are saved in the local SQLite file `data/jarvis.sqlite3`. Open **History** to resume a chat or use **New chat** to start a separate conversation. Set `JARVIS_DB` before launching to use a different database file.

## Automatic web search

JARVIS searches for explicit lookups and questions that clearly need current information, such as weather, news, scores, and prices. Ordinary chats, writing tasks, and questions about a shared page stay local. Only the search query goes to the search provider. Ollama writes the reply using the result snippets and JARVIS shows the source links below it. Turn off **Settings → Search the web when needed** to keep all chat turns offline.

DuckDuckGo is the default and needs no key. If its results are unavailable, JARVIS shows a link to run the search manually. To use another provider, set `BRAVE_SEARCH_API_KEY` or set `JARVIS_SEARXNG_URL` to a SearXNG instance with JSON search enabled before starting `./run.sh`. If both are set, JARVIS uses SearXNG.

The default transcription model path is `~/.cache/openwhispr/parakeet-models/parakeet-unified-en-0.6b`. Set `JARVIS_PARAKEET` or `JARVIS_KOKORO` to use the same model files from a different directory.

For Hindi and Hinglish speech recognition, run `./setup.sh --hindi` once to download multilingual Whisper Small (about 375 MB), then restart JARVIS. Say **Jarvis, Koi Si bajao Spotify se** or **Jarvis, Spotify pe Kesariya chala do**. Spotify requests work in Romanized Hindi and Devanagari. English commands still use Parakeet, and unrecognized speech can fall back to Whisper locally. Set `JARVIS_HINDI=0` to disable the fallback.

- [Qwen3 on Ollama](https://ollama.com/library/qwen3)
- [Kokoro 82M model card](https://huggingface.co/hexgrad/Kokoro-82M)
- [Phonon 31M model card](https://huggingface.co/gradium/phonon-31m-en)
- [Qwen3-TTS 0.6B model card](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice)
- [Parakeet Unified model card](https://huggingface.co/nvidia/parakeet-unified-en-0.6b)

## Browser and terminal actions

Use **Actions** to open a web address, run a Google search, or execute a terminal command. `Open example.org` and `Search for local concert listings in my browser` open your default browser. `Look up local concert listings` and `What's the weather tomorrow in Boston?` search inside JARVIS. For terminal requests such as `Run command df -h`, review the action and click **Run command**.

Site-specific commands such as `Search PewDiePie on YouTube`, `Search GitHub for sqlite extensions`, and `Go to Reddit` go directly to the named website in your default browser.

Commands run in the JARVIS project directory as arguments to an executable. They have no interactive terminal input. A leading `sudo` or the **Run as administrator** option uses PolicyKit to show the native Linux authentication dialog when authorization is required. Start JARVIS as your desktop user so PolicyKit can find your graphical session.

### Share a browser tab with JARVIS

To let JARVIS read a page in Zen or Firefox, open `about:debugging#/runtime/this-firefox`, choose **Load Temporary Add-on**, and select `browser-extension/manifest.json`. In Chromium, open `chrome://extensions`, enable **Developer mode**, choose **Load unpacked**, and select the `browser-extension` directory. Reload the JARVIS console after loading the add-on. Zen and Firefox unload temporary add-ons when the browser closes.

On the tab you want to share, open the **JARVIS · Share page** toolbar button and click **Share this page with JARVIS**. When the add-on says **Page attached**, click **Open JARVIS**. Ask your question in JARVIS to use the page's title, URL, and up to 6,000 characters of visible text for one reply, or click **✕** to discard it. The raw page text stays out of chat history. Sharing reads one tab at a time and requires the toolbar click each time.

### Ask about your desktop

When you start JARVIS in your GNOME desktop session, the animated amber orb appears near the bottom right. Drag it to move it. Click it normally for a microphone-first conversation (text model until you explicitly request a screenshot). Hover over the idle orb and click **Share screen** to capture one frame of your selected display. On first use, select the display in GNOME’s screen-sharing dialog and allow it to remember your selection if that option appears. GNOME may ask again if the permission or display changes. Start speaking when the orb shows **Recording**. It reacts to your voice and sends your question after two seconds without detected speech, with a screenshot in a screen-sharing conversation or when explicitly requested by voice. Click the orb before speaking to leave the screenshot attached for a typed question.

Screen questions use the first installed model from `qwen3-vl:4b-instruct`, `qwen3-vl:2b-instruct`, `qwen3-vl:2b` and `qwen2.5vl:3b`. The orb answers through your desktop speakers while the browser can stay closed. Click the orb while it’s reading the screen or speaking to stop the reply. JARVIS saves the question and answer in History. The orb stays visible during capture and may appear in the screenshot. The OS capture stream closes before the microphone opens.

Say **Jarvis, stop** or **Jarvis, wait** to interrupt a reply. The orb listens for these phrases with a sensitive keyword detector and checks the microphone against JARVIS’s playback before cutting the reply. Keep talking, or wait for the orb to listen for your follow-up. History keeps the completed audio clips from an interrupted reply.

Say **Jarvis, end** to return to standby, **Jarvis, pause the video** to pause the active browser video, or **Jarvis, fullscreen** and **Jarvis, exit fullscreen** to control YouTube fullscreen. These commands cut off recording when detected, and the orb goes back to standby. Words that follow them do not become a command. After confirmed browser video playback, the orb returns to standby automatically. If wake-word detection is enabled, you can give these commands while watching.

Say **Jarvis, terminate** to close the orb and shut down the JARVIS server.

Say **Open Zen Browser**, **Open WezTerm**, **Open system settings**, or **Open Files** to launch a desktop app. You can also enter these commands in the web console.

The orb can infer when a question needs a screenshot. Say **Can you help me with this LeetCode question?** or **What does this error mean?** to share a single frame for that answer. Include the question, code, or error in your request to give JARVIS the context directly. Say **no screenshot** to keep a request voice-only.

The orb stays open and keeps listening locally until you end the conversation. Click the orb during a reply or follow-up, or right-click and choose **End conversation**. In a screen-sharing conversation, switch tabs or scroll and say **Look at this page**, **I scrolled down**, **I opened a different webpage**, or **Take another screenshot** to capture the current screen and continue in the same conversation. Other follow-ups use the most recent screenshot. In microphone-first mode, say **Look at this**, **Look at my screen**, **What can you see?**, or **Take a screenshot** to capture a single frame and answer with the vision model. The orb then returns to microphone-first mode: the frame is discarded and later ordinary questions use the text model. Passive navigation cues such as **I scrolled down** only trigger fresh screenshots in a Share screen session.

Right-click the orb to open JARVIS, choose a different display, or hide it until restart. Start with `./run.sh --no-widget` to run the console without it. The widget uses the system Python with GTK 3, PyGObject and Pillow, the XDG ScreenCast portal, GStreamer with its PipeWire plugin, FFmpeg and PulseAudio-compatible audio. It reuses OpenWhispr's Silero ONNX model for speech detection. Set `JARVIS_VAD_MODEL` if that model is installed at a different path.

### Spotify playback

Say or type **Play Wildflower by Billie Eilish**, **Play Blinding Lights on Spotify**, or **Open Wildflower by Billie Eilish on Spotify**. Play requests resolve a track and try to start playback; open requests navigate to the track without explicitly starting it. A direct Spotify track URL or URI also works with play. JARVIS uses your signed-in Spotify account, not the language model, to control playback.

For the most reliable playback, install [`spotify_player`](https://github.com/aome510/spotify-player#installation) (requires Spotify Premium), or place the executable in `data/bin/spotify_player`. Open the Spotify desktop app and sign in, then run:

```sh
./run.sh --spotify-auth
./run.sh --spotify-status
./run.sh --spotify-play "Wildflower by Billie Eilish"
```

Approve Spotify's authorization prompts. The CLI uses JARVIS-specific configuration and cache under `data/spotify-player`; keep this directory private. The status command reports whether the CLI, authorization marker, desktop MPRIS and Connect devices are available. The play test bypasses Ollama, microphone and orb. For open-only testing use `./run.sh --spotify-open "Wildflower by Billie Eilish"`.

By default JARVIS controls the active Spotify Connect device. If there is no active device, it can connect to a single available computer. To explicitly choose a device, use its exact name from `--spotify-status`:

```sh
JARVIS_SPOTIFY_DEVICE="My Computer" ./run.sh
```

The same environment variable works with `--spotify-play`. If playback cannot be confirmed, check the selected device and that Spotify is open and signed in. Without an authorized CLI, JARVIS can try Linux MPRIS and Spotify URI launching (including native/Flatpak installations); these do not guarantee autoplay. If no track can be matched, JARVIS opens Spotify search instead. Public web/catalog search fallbacks send the requested song title/artist to external services. The orb pauses its microphone after a playback handoff; click it to resume the conversation.

## Personal assistant (Phase 2)

Both the orb and the browser chat recognize explicit personal-assistant commands before calling Ollama. The browser's existing Actions dialog remains available. Voice actions only open HTTP(S) URLs or supported site searches; they do not execute shell commands.

### Memory

- `Remember that I prefer Python over JavaScript.`
- `What do you remember about me?`
- `Forget memory 1` (use the ID from the memory list), or `Forget that I prefer Python over JavaScript` (exact match).

Saved facts persist across chats and restarts in `data/personal.sqlite3`. The normal chat prompt receives a small selection of saved facts, ranked by shared words and recency. Only explicit remember commands save facts; this version does not automatically extract memories from conversations. Forgetting a fact removes the memory entry, not the original chat transcript. The local database and chat history are not encrypted; do not store passwords, secrets, or other information you would not want stored there.

### Semantic document search

Install an Ollama embedding model and (optionally) PDF text extraction:

```sh
ollama pull nomic-embed-text
sudo apt install poppler-utils
./run.sh --personal-index "$HOME/Documents/MyDocuments"
./run.sh --personal-search "papers about neuronal degeneration"
```

Choose an existing document folder inside your home directory. The index is opt-in, stored locally, and never uploaded. Text, Markdown, RST, CSV, text-based PDF and DOCX are supported. This version scans at most 300 eligible files per run, 5 MB per file, at most 32 chunks per file (roughly the first 38,000 normalized characters; PDF extraction is additionally capped at 50 pages). It skips hidden files, symlinks, common runtime/credential directories and suspicious secret filenames, but cannot reliably identify every sensitive document. Index only folders you intend to share with your local assistant. Scanned/image-only PDFs require OCR elsewhere. Re-run indexing after editing documents; changed or missing files are excluded from results until reindexed. `JARVIS_EMBED_MODEL` selects an alternate Ollama embedding model; use the same model when indexing and searching.

Ask `Find my documents about tau pathology` or `Search my files for rental agreements`. Results show paths and excerpts of up to five distinct files, ranked by cosine similarity of embeddings. `Clear my file index` removes the indexed contents and vectors, not the original files. `Index folder ...` in conversation gives the terminal command; indexing itself is currently CLI-only, avoiding a long-running voice turn. The index and saved search responses in chat history contain document text.

### Reminders and file watches

- `Remind me in 30 minutes to stretch` or `Remind me to stretch in 30 minutes`.
- `List my reminders` / `Cancel reminder 1`.
- `Notify me when the file ~/Downloads/report.pdf exists` (exact path; a one-shot existence check, not a download completion detector).

Install `sudo apt install libnotify-bin` for Linux desktop notifications. The worker checks about every two seconds while JARVIS runs. Pending tasks survive restarts; overdue pending reminders fire on startup. JARVIS does not wake a sleeping machine or deliver reminders when stopped. If the notification fails, the reminder is marked due and remains visible in the reminder list. No arbitrary shell commands are executed by the worker.

### Gmail and Google Calendar (optional)

This version uses a Google desktop OAuth client and read-only Gmail and owned-calendar event scopes. You must create your own OAuth client in Google Cloud Console; JARVIS does not ship client credentials.

1. Create/select a [Google Cloud project](https://console.cloud.google.com/), enable Gmail API and Google Calendar API, and configure the OAuth consent screen (external/personal users may need to add their account as a test user).
2. Create an OAuth client ID of type **Desktop app**, download its client JSON file, and keep it private.
3. Run:

```sh
./run.sh --google-setup
./run.sh --google-auth "$HOME/Downloads/client_secret.json"
```

Sign in and grant Gmail read access and Calendar event access in the browser. Use the actual downloaded filename. The token is stored in `data/google/token.json` with owner-only file permissions. External OAuth apps left in testing may require periodic reauthorization. See [Gmail quickstart](https://developers.google.com/workspace/gmail/api/quickstart/python) and [Calendar quickstart](https://developers.google.com/workspace/calendar/api/quickstart/python) for Google-side setup.

Commands: `Summarize my unread emails`, `Check my inbox`, `Search my emails for invoices`, `What is my schedule tomorrow?`, `What meetings do I have this week?`. Email requests retrieve up to eight messages' metadata and snippets; summaries use the local Qwen model and are not full-email summaries. Calendar reads up to twenty events on the primary calendar; “this week” means the next seven days including today. Calendar creation supports a single 30-minute event with a popup at its start. Say `Add a reminder to my Google Calendar to check laundry tomorrow at 3 PM`, then `Confirm calendar event` (or `yes`) in the same conversation. Dates supported: today, tomorrow, weekdays, or YYYY-MM-DD, with AM/PM or unambiguous 24-hour time. Reauthorize with the original client JSON to grant the new scope. No Gmail sending/deletion, calendar editing/deletion or invitations are supported. Email/calendar replies are saved in local chat history. Google receives the requested API queries; no email content is sent to an external LLM. Remove the local token and revoke access in your Google Account to disconnect. Do not upload the data directory or OAuth JSON files.

### Browser voice commands

`Open YouTube to Nexpo` opens the verified @Nexpo channel. `Open YouTube to @handle` navigates to the requested handle; other names open a YouTube search rather than guessing a channel. `Search YouTube for Python tutorials`, `Open Reddit`, `Open GitHub`, and `Google restaurants nearby` also work from the orb. Spotify tracks retain their separate playback route. Test the browser directly with `./run.sh --personal-browser "Open YouTube to Nexpo"`. Orb logs `[Personal/orb] action=browser_open` when routed.

Run the regression suite with `python3 -m unittest test_personal_assistant test_spotify_desktop test_screen_capture`.

### Follow-up voice navigation and flexible calendar requests

Reload the updated browser add-on using `about:debugging#/runtime/this-firefox` in Zen/Firefox (or Reload at `chrome://extensions` in Chromium). Keep a JARVIS console tab open at the address printed by `./run.sh` and reload it after updating the add-on. Open YouTube, click the extension icon, and choose **Enable voice navigation on this site**. Accept only the site's permission. Then use the orb: “Open YouTube to Nexpo”, “Open the first video”, “Go back”, “Scroll down”, or “Play the second video”. The add-on resolves links in the active, approved tab, not screenshots. Numbered videos/results are YouTube-specific. Numbered links and exact named links work for visible same-origin HTTPS links on other approved sites. It does not click arbitrary buttons, submit forms, or navigate cross-origin links. Disable voice navigation on any site from the add-on popup. Firefox temporary add-ons need reloading after a browser restart. If the JARVIS server address changes, enable voice navigation again to re-pair.

Calendar creation accepts title, date and time in varying order, including spoken numbers, weekdays, month/day names, US numeric dates and explicit ISO dates. If a date or time is missing, supply it in the next reply. Every event is still previewed before creation; say “confirm calendar event” or “cancel calendar event”. To diagnose the parser without creating an event:

```bash
./run.sh --personal-calendar-preview "Add a reminder to my Google Calendar for tomorrow at 3 PM to check laundry"
JARVIS_CALENDAR_DEBUG=1 ./run.sh
```

The debug option logs event text to your terminal. The preview does not access Google or create an event. Existing Calendar write authorization is required for confirmed events.

### Video titles

Say “Open the video called The Darkest Corners of the Internet” on an authorized YouTube page, or “Open The Darkest Corners” after opening YouTube in the same conversation. Open/play/watch title commands in that conversation target YouTube; use explicit Spotify or song/artist wording to switch to music. Matching uses loaded, visible video links: exact normalized title first, then unique word-boundary substring, then conservative whole-title spelling similarity. Ambiguous matches prompt for a more specific title or a video number. Scroll to load more items if needed. Reload and re-pair the extension after installing this update. No external search or screenshot is required.

### Browser media controls

After opening YouTube with JARVIS and enabling voice navigation in the browser add-on, say “Play the video”, “Pause”, “Resume”, “Mute the video”, “Unmute”, “Set volume to thirty five percent”, “Turn the volume down”, “Fast forward 15 seconds”, “Rewind 30 seconds”, or “Restart the video”. Explicit video commands also work without earlier YouTube context on an active authorized HTTPS tab. Short commands such as “Pause” and “Turn it up” also route directly to the active authorized browser tab, without any earlier chat context. Relative volume steps are 10 percentage points. Bare fast-forward/rewind steps are 10 seconds. Media controls adjust the webpage's HTML media player, not system sound or Spotify. Video selection by title or number is unchanged. “Scroll forward”/“Scroll backward” scroll the webpage; “Go back”/“Go forward” navigate browser history. A browser may block playback until you manually click the player once; live streams and embedded cross-origin players may not support seeking or volume control. Navigation requires the active authorized tab. Reload the extension and JARVIS console after updating the add-on. The paired console can refresh its navigation token when JARVIS restarts.

Seeking commands such as “skip forward”, “skip ahead thirty five seconds”, “rewind twenty seconds”, and “fast forward a minute” work even in a new conversation, provided an authorized browser tab is active. Bare skip forward defaults to ten seconds; “go forward” and “go back” alone still navigate browser history. The extension now checks whether the seek completed before reporting success. `[Browser]` logs show the action and response. Reload the extension and reenable voice navigation after installing the update.

### Quiet seeking and desktop echo cancellation

Verified video seek/restart results are saved in history but not spoken, in both
orb and web chat. Failed or unconfirmed seeks still get a spoken response.

To reduce speaker audio reaching the native orb/wake microphone, stop JARVIS,
install `pulseaudio-utils` and optionally `pavucontrol`, then run
`./run.sh --audio-setup` and `./run.sh`. The optional setup loads a WebRTC
`module-echo-cancel` virtual microphone and output and changes the session's
default output to the virtual sink. It does not persist the module across audio
server restarts. JARVIS automatically selects `jarvis_aec_source` if present.
Audio routing is manual only: JARVIS no longer runs a periodic routing monitor. The optional `--audio-setup` routes existing browser streams once; use `--audio-route` explicitly to route new browser streams if desired. If audio stutters, stop JARVIS and run `./run.sh --audio-disable` to restore direct playback. This also restores streams on the dedicated JARVIS virtual output to its physical master. Headphones remain the most reliable way to prevent speaker leakage without changing playback routing.
Use `./run.sh --audio-status` to inspect routing and `./run.sh --audio-disable`
to restore the previous default output and unload JARVIS's module. Stop JARVIS
before disabling. `JARVIS_MIC_SOURCE` overrides the microphone for native voice
and wake-word capture; browser web-console recording uses its own input setting.
No screen capture or conversation timeout behavior is changed.

### Multi-tab controls and silent YouTube actions

After installing the update, reload the extension and local console, and enable voice navigation on YouTube. Keep an authorized tab active for normal commands; the console heartbeat can also service explicit tab commands if the console is open (browser background timer throttling may delay it). “Switch to Nexpo”, “Switch to the previous tab”, “What tabs do I have open?”, “Pause the other video”, “Mute all YouTube tabs”, “Pause all videos”, “Skip forward 30 seconds on the Nexpo tab”, “Close this tab”, and “Open the first video in a new tab” work with authorized HTTPS tabs; optional all-tab discovery also enables listing and switching other non-private tabs. Ambiguous tab matches are reported rather than guessed. Regular commands target the active authorized tab, not the website opened earlier in the conversation. Explicit background controls leave the active tab unchanged. Previous-tab tracking uses activation events and available last-accessed times. Tab titles are matched against actual titles/URLs, not video content or arbitrary descriptions.

All routine successful browser actions are silent in the orb and web console, including website opens/searches, scrolling, video selection, playback, volume, seeking, tab switching and browser history. Browser results remain in chat history or logs. Errors, ambiguous targets, explicit information requests (such as listing tabs), and calendar, personal-assistant, screen and ordinary conversational answers still receive spoken replies. “Play the second video” and “Play the video called ...” now request playback after the selected page loads and check whether the media is paused. A genuine autoplay restriction requires the user's permission: in Zen/Firefox open YouTube, Ctrl+I → Permissions → Autoplay → Allow Audio and Video (uncheck Use Default). No global browser settings are changed by JARVIS. Browser logs distinguish autoplay denial, interrupted playback and other failures. Live playback remains subject to browser and website policy.


### Live browser awareness and volume control

Reload the extension (Zen/Firefox: `about:debugging#/runtime/this-firefox`; Chromium: `chrome://extensions`) and reload the local JARVIS voice console at the server address. Keep that console open in a separate tab. In the extension popup choose **Enable all-tab discovery & switching** and accept the optional browser `tabs` permission. This authorizes reading open tab titles and switching tabs in the paired browser profile; it does not authorize reading or controlling webpage content. Page control still requires **Enable voice navigation on this site** on each HTTPS origin. Private/incognito tabs are excluded. Tab names are queried when a command runs, not cached from conversation history. A paired console automatically refreshes the short-lived navigation token after JARVIS restarts. Temporary Firefox/Zen extensions still need to be loaded again after restarting the browser.

Start a new orb conversation and try “What tabs do I have open?”, “What tab am I on?”, “Switch tabs”, “Switch to the tab called Nexpo”, “Switch to tab two”, “Switch to the tab on the left”, or “Switch to the previous tab”. Numbered tab selection uses the live list, ordered by the last-focused browser window first and tab position within each window. A list displays up to 60 titles; numbering can change when tabs are opened, closed, moved or when windows change. Tab titles are not pushed into the language model on every poll. The current authorized active origin is reported locally for interpreting ambiguous short video-title commands; stale reports expire after five seconds. Tab switching and explicit media commands do not require this report. Tab listing is spoken, successful switches and other routine actions are silent. If nothing is connected, JARVIS reports the pairing problem rather than inventing a tab.

“Turn up the volume”, “Make YouTube louder”, “Turn the volume up by twenty percent”, “Set YouTube volume to eighty percent”, and “Turn it up” work in a fresh conversation on the active authorized player. Increasing volume also unmutes the player. The add-on checks the resulting media volume, retries the same absolute target (not the delta), and attempts YouTube's own player volume API if the HTML media element rejects the change and the browser supports main-world scripting. Explicit system volume and Spotify commands are kept separate. Live browser and audio-device behavior must still be verified on the user's machine. To revoke tab metadata access, remove the add-on's optional tabs permission in the browser's extension settings; per-site control can be disabled in the popup.

### YouTube volume diagnostics

Reload the updated browser extension (version 1.5.1), reload the local console and the YouTube page, and confirm voice navigation is enabled for YouTube. Try `Set the video volume to 20 percent`, `Turn up the volume`, then `What is the video volume?`. Relative changes default to ten percentage points. The status command reports both the site player and HTML video element volume, plus mute state, when available. The site-player methods on youtube.com are not a guaranteed public API; if unavailable, the HTML fallback is reported as unverified for the site's own slider. These commands do not control system output or exceed 100 percent. Successful adjustments remain silent. Check `[Personal/orb]` and `[Browser]` in the server terminal, and `[JARVIS volume]` in the extension inspection console for before/target/after values.

### Scroll controls (extension 1.5.2)

Reload the extension and local console after updating. Say “scroll up”, “scroll back up”, “scroll down” or “scroll up the page” on an authorized active tab; no conversation history is required. Scrolling now targets a central visible scrollable pane when present, otherwise the document, and checks the direction of the resulting scroll. In screen-sharing mode a standalone scroll command does not request a pre-action screenshot; a subsequent request to inspect the page or report that you scrolled still refreshes visual context. Successful scrolls and reaching the boundary remain silent; unverified movement is reported. Server logs show `[Browser] action=up` and the result, and the extension inspection console shows `[JARVIS scroll]` with before and after positions. Complex pages with cross-origin frames or unusual custom scrolling may still need additional support.

### Video fullscreen

Say “fullscreen video”, “make the video full screen” or “exit fullscreen” on the active authorized YouTube tab. JARVIS focuses YouTube’s fullscreen button, activates it with Enter through the local `ydotool` service, and checks whether the player changed state. Successful actions are silent. Reload the add-on and refresh the YouTube tab after installing the update.

### Native voice activity detection

Normal orb recording uses a Silero speech probability threshold of 0.80 and a
normalized RMS gate of 0.03 when started with `./run.sh`. Speech onset requires
five positive 32 ms frames within the last eight. During replies, the orb checks
for interruption keywords and uses a more sensitive speech detector for its
transcription fallback. The normal recording thresholds are adjustable at launch:

```sh
JARVIS_VAD_THRESHOLD=0.85 JARVIS_VAD_MIN_RMS=0.02 ./run.sh
```

If quiet speech gets rejected, lower the RMS gate (0 disables it) or the
confidence threshold. `JARVIS_VAD_DEBUG=1 ./run.sh` prints aggregate confidence,
RMS and accepted frame counts during native capture to stderr; no audio or
transcripts are printed by this diagnostic. VAD does not identify the speaker,
so loud nearby video narration can still pass both gates. The idle wake-word
spotter boosts quiet input before recognizing **Jarvis** and uses its own
`JARVIS_WAKE_THRESHOLD` (default 0.12). Say **Jarvis, open Files** as one
utterance. The orb uses a more sensitive speech detector for the first command
after wake. Browser-console recording
also has a separate capture path. The two-second utterance end and three-minute
session timeout are unchanged. No playback routing or audio module changes are
made by this update.
