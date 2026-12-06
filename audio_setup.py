"""Opt-in desktop acoustic echo cancellation via PulseAudio/PipeWire."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import re

SOURCE = 'jarvis_aec_source'
SINK = 'jarvis_aec_sink'
STATE = Path(__file__).resolve().parent / 'data' / 'jarvis-audio.json'


def pulse(*args):
    try:
        return subprocess.check_output(['pactl', *args], text=True, stderr=subprocess.PIPE, timeout=8).strip()
    except FileNotFoundError as exc:
        raise RuntimeError('Install pulseaudio-utils (pactl is required).') from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f'pactl {args[0]}: {exc.stderr.strip()}') from exc


def names(kind):
    return {row.split()[1] for row in pulse('list', 'short', kind).splitlines() if len(row.split()) >= 2}


def objects(kind):
    rows = json.loads(pulse('-f', 'json', 'list', kind))
    if not isinstance(rows, list):
        raise RuntimeError('Unexpected pactl JSON output.')
    return rows


def browser_stream(row):
    props = row.get('properties') or {}
    labels = ' '.join(str(props.get(key, '')) for key in (
        'application.name', 'application.process.binary', 'application.id', 'node.name'))
    return bool(re.search(r'\b(?:zen(?:-browser|-bin)?|firefox(?:-bin)?|chromium(?:-browser)?|chrome|brave(?:-browser)?|vivaldi|opera|librewolf|waterfox|floorp|msedge|microsoft edge)\b', labels, re.I)) and not bool(re.search(r'echo.cancel|jarvis_aec', labels, re.I))


def route_browser(*, report=print):
    """Move browser streams on the AEC physical output, never other devices."""
    if not STATE.is_file():
        raise RuntimeError('Run ./run.sh --audio-setup first.')
    state = json.loads(STATE.read_text())
    master = state.get('master_sink') or state.get('sink')
    outputs = {str(row['index']): row['name'] for row in objects('sinks')}
    if SINK not in outputs.values() or master not in outputs.values():
        raise RuntimeError('Echo-cancel output or its physical output is missing; run --audio-setup.')
    moved = 0
    for row in objects('sink-inputs'):
        if not browser_stream(row):
            continue
        current = outputs.get(str(row.get('sink')))
        if current == SINK:
            continue
        if current != master:
            report(f'[Audio] Browser stream {row["index"]} is on a different output ({current}); leaving it alone.')
            continue
        try:
            pulse('move-sink-input', str(row['index']), SINK)
        except RuntimeError as exc:
            report(f'[Audio] Could not route browser stream {row["index"]}: {exc}')
        else:
            moved += 1
            report(f'[Audio] Routed browser stream {row["index"]} to {SINK}')
    return moved


def setup():
    sources, sinks = names('sources'), names('sinks')
    if SOURCE in sources and SINK in sinks:
        if not STATE.is_file():
            raise RuntimeError('Existing JARVIS audio devices have no setup state; inspect --audio-status before changing routing.')
        pulse('set-default-sink', SINK)
        route_browser()
        print('JARVIS echo cancellation already exists; browser routing checked.')
        return
    if SOURCE in sources or SINK in sinks:
        raise RuntimeError('Only one JARVIS audio device exists. Remove the old echo-cancel module first.')
    mic = os.getenv('JARVIS_AEC_MIC') or pulse('get-default-source')
    sink = os.getenv('JARVIS_AEC_SINK') or pulse('get-default-sink')
    if mic not in sources or mic.endswith('.monitor') or mic == SOURCE or sink not in sinks or sink == SINK:
        raise RuntimeError('Select a physical microphone and speaker first. A monitor source is not a microphone.')
    previous_sink, previous_source = pulse('get-default-sink'), pulse('get-default-source')
    STATE.parent.mkdir(parents=True, exist_ok=True)
    module = pulse('load-module', 'module-echo-cancel', 'aec_method=webrtc',
                   'source_name='+SOURCE, 'sink_name='+SINK, 'source_master='+mic, 'sink_master='+sink)
    try:
        if SOURCE not in names('sources') or SINK not in names('sinks'):
            raise RuntimeError('Echo cancellation did not expose both virtual devices.')
        pulse('set-default-sink', SINK)
        if pulse('get-default-source') == SOURCE and previous_source != SOURCE:
            pulse('set-default-source', previous_source)
        STATE.write_text(json.dumps({'module': module, 'sink': previous_sink, 'source': previous_source, 'master_sink': sink, 'master_source': mic}))
    except Exception:
        # Restore the physical output before unloading if setup fails.
        try:
            if pulse('get-default-sink') == SINK:
                pulse('set-default-sink', previous_sink)
        finally:
            pulse('unload-module', module)
        raise
    print(f'JARVIS echo-cancel microphone: {SOURCE}\nDesktop output: {SINK}\nPhysical microphone: {mic}\nPhysical output: {sink}')
    try:
        route_browser()
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(f'Browser routing could not be verified: {exc}')
    print('Use --audio-status during playback to verify browser routing.')
    print('Restart JARVIS. To undo: ./run.sh --audio-disable')


def disable():
    if not STATE.is_file():
        print('No JARVIS audio setup state found; no audio changes made.')
        return
    state = json.loads(STATE.read_text())
    # Module IDs may be reused after audio-server restart; verify identity first.
    modules = [line.split('\t') for line in pulse('list', 'short', 'modules').splitlines()]
    found = next((row for row in modules if len(row) >= 3 and row[1] == 'module-echo-cancel'
                  and 'source_name='+SOURCE in row[2] and 'sink_name='+SINK in row[2]), None)
    if not found:
        STATE.unlink()
        print('JARVIS echo-cancel module is no longer loaded.')
        return
    if pulse('get-default-sink') == SINK and state['sink'] in names('sinks'):
        pulse('set-default-sink', state['sink'])
    if pulse('get-default-source') == SOURCE and state['source'] in names('sources'):
        pulse('set-default-source', state['source'])
    # Restore every stream on JARVIS's virtual output to its physical master.
    try:
        outputs = {str(row['index']): row['name'] for row in objects('sinks')}
        master = state.get('master_sink') or state.get('sink')
        if master in outputs.values():
            for row in objects('sink-inputs'):
                if outputs.get(str(row.get('sink'))) == SINK:
                    pulse('move-sink-input', str(row['index']), master)
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(f'Playback stream restore: {exc}')
    pulse('unload-module', found[0])
    STATE.unlink()
    print('JARVIS echo cancellation disabled. Restart JARVIS.')


def status():
    print('Default microphone: '+pulse('get-default-source'))
    print('Default output: '+pulse('get-default-sink'))
    print('Echo-cancel microphone: '+('available' if SOURCE in names('sources') else 'not loaded'))
    print('Echo-cancel output: '+('available' if SINK in names('sinks') else 'not loaded'))
    print('JARVIS microphone override: '+os.environ.get('JARVIS_MIC_SOURCE', '(automatic when running run.sh)'))
    outputs = {str(row['index']): row['name'] for row in objects('sinks')}
    inputs = {str(row['index']): row['name'] for row in objects('sources')}
    for kind, key, devices in [('sink-inputs', 'sink', outputs), ('source-outputs', 'source', inputs)]:
        print('Playback streams:' if key == 'sink' else 'Recording streams:')
        for row in objects(kind):
            props = row.get('properties') or {}
            label = props.get('application.name') or props.get('application.process.binary') or '(unknown)'
            device = devices.get(str(row.get(key)), '(unknown)')
            expected = SINK if key == 'sink' else SOURCE
            flag = ' [AEC]' if device == expected else ' [not AEC]'
            print(f'  {row["index"]}: {label} -> {device}{flag}')



if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['setup','disable','status','route'])
    try:
        action = parser.parse_args().action
        if action == 'route':
            print(f'Browser streams moved: {route_browser()}')
        else:
            globals()[action]()
    except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as exc:
        parser.exit(1, f'Audio setup: {exc}\n')
