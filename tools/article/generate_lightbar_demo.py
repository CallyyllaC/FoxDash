"""Reproduce the article assets: python tools/article/generate_lightbar_demo.py.

Requires the FoxDash environment, Pillow, and ffmpeg/ffprobe + ImageMagick on PATH. No hardware is opened.
The --verify-only option checks the saved lossless media and frame evidence.
"""
from __future__ import annotations

import argparse
import bisect
import gzip
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from foxdash_lite.telemetry import TelemetrySnapshot

# This whitelist is also the privacy boundary for the published audit trail.
FIELDS = ('rpm', 'speed_mph', 'engineDemandProxy', 'injFlow', 'gear',
          'efficiencyScore', 'moodScore', 'guidanceCorrection', 'guidanceReason',
          'drivingState', 'dpfRegenerationActive', 'dpfStatus', 'fapTemp',
          'telemetryValid', 'obdConnection')
SOURCE_DIR = ROOT/'backup/FoxDash_Runtime_Refactor/CarOBD/logs'
SOURCE_SHA256 = '9f256e01d313641814a0da0057da9a2ea02372c877873650aac505ed043bc258'
SOURCE_BYTES = 17727070
# Poll indexes are zero-based file order, not absolute journey times.
SCENES = [
    ('cruising', 'Comfortable cruising', 750,
     'Brief comfortable baseline.', 6),
    ('acceleration', 'Asking the engine for more', 2882,
     'Rising demand, acceleration and a real gear change.', 18),
    ('lugging', 'Low revs, too much work', 729,
     'Low-RPM strain, positive guidance, then recovery.', 18),
    ('fuel-cut', 'Letting momentum do the work', 7179,
     'High demand gives way to fuel-cut engine braking.', 18),
    ('regeneration', 'A confirmed regeneration', 1405,
     'Changing demand leads into the confirmed amber override.', 24),
]
FPS, HZ, PLAYBACK_RATE = 25, 50, 2
DISPLAY_STEP = HZ * PLAYBACK_RATE // FPS
SIZE = {'standard': (1280, 768), 'led': (1280, 1040)}
CYAN, MAGENTA, INK, TEXT, MUTED = '#22dbff', '#f04cff', '#03050a', '#eefbff', '#9cabbc'
LED_X, LED_STEP, LED_W = 64, 48, 38


def public_telemetry(snapshot):
    return {key: getattr(snapshot, key) for key in FIELDS}


def monitor_rgb(rgbw):
    """Approximate an additive neutral W emitter on an sRGB monitor, no gain."""
    def srgb(v):
        v = min(1.0, max(0.0, v / 255))
        return round(255 * (12.92*v if v <= .0031308 else 1.055*v**(1/2.4)-.055))
    return tuple(srgb(c + rgbw[3]) for c in rgbw[:3])


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def replay(path):
    # Reuse the recorded ELM and actual ISO-TP reader, including poll health.
    from tools.bench.raw_capture import RecordedElm, iter_polls, recorded_reader
    from foxdash_lite.telemetry_calibration import CalibratedTelemetryEngine
    from foxdash_lite.telemetry_engine import parse_timestamp_seconds
    engine, elm = CalibratedTelemetryEngine(session_id='article'), RecordedElm()
    reader = recorded_reader(elm)
    snapshots, times, samples = [], [], []
    base = None
    for index, poll in enumerate(iter_polls(path)):
        elm.begin_poll(poll)
        result = reader._poll_once()
        stamp = parse_timestamp_seconds(next(iter(poll.timestamps.values())), index)
        if base is None:
            base = stamp
        t = stamp - base
        assert not times or t > times[-1], 'Non-monotonic capture clock'
        snapshots.append(engine.process(result.canonical, timestamp='relative',
            sample=poll.sample, source_time_s=t, poll_ok=result.poll_ok,
            poll_health=result.poll_health, obd_connection='replay'))
        times.append(t)
        samples.append(poll.sample)
    return snapshots, times, samples


def simulate(snapshots, times, starts, durations):
    from foxdash_lite.led_app import LedApp, LedFrameMapper
    from foxdash_lite.blinkstick_rgbw import BlinkStickProRgbw
    from foxdash_lite.runtime_types import DashboardState, EnvironmentSnapshot
    # These objects never start a thread or connect to USB.
    app, mapper, transport = LedApp(None), LedFrameMapper(), BlinkStickProRgbw(24)
    clips = [[] for _ in starts]
    target, index = None, -1
    for tick in range(max(start+duration*HZ for start,duration in zip(starts,durations))):
        now = tick/HZ
        next_index = bisect.bisect_right(times, now) - 1
        if next_index != index:
            index = next_index
            state = DashboardState(snapshots[index], EnvironmentSnapshot(), index+1, 'recorded')
            target = mapper.render(state, now=now)
        seed = dict(rgbw=app._current_frame, brightness=app._current_brightness,
                    mode=app._previous_mode) if tick in starts else None
        frame, brightness = app._animate_toward(target, 1/HZ)
        for scene, start in enumerate(starts):
            if start <= tick < start + durations[scene]*HZ:
                transport.set_frame(frame)
                transport.set_brightness(brightness)
                clips[scene].append(dict(t=(tick-start)/HZ, poll_index=index,
                    telemetry=public_telemetry(snapshots[index]),
                    target_rgbw=target.frame, smoothed_rgbw=frame,
                    brightness=brightness, mode=target.mode,
                    width=target.band_width, position=target.guidance_position,
                    usb_grbw=transport.build_frame()))
                if tick == start:
                    clips[scene][-1]['smoothing_seed'] = seed
    return clips


async def dashboard_frames(snapshots, times, start, duration, work):
    """Use the existing benchmark harness pattern and actual Textual compositor."""
    import asyncio
    import re
    import time
    import xml.etree.ElementTree as ET
    import foxdash_lite.app as app_module
    from foxdash_lite.app import FoxDashApp
    from foxdash_lite.state_store import DashboardStateStore
    from concurrent.futures import ThreadPoolExecutor

    class Clock:
        now = 0.0
        def monotonic(self):
            return self.now
        def __getattr__(self, key):
            return getattr(time, key)

    class CaptureApp(FoxDashApp):
        CSS_PATH = str(Path(app_module.__file__).with_name('theme.tcss'))
        def set_interval(self, *args, **kwargs):
            return None  # Same manual 10 Hz drive as tools/bench/bench_ui.py.

    clock, real_time = Clock(), app_module.time
    store = DashboardStateStore(source_name='replay')
    app = CaptureApp(state_store=store, refresh_hz=10, show_frame_counter=False)
    paths = []
    pool = ThreadPoolExecutor(max_workers=4)
    pending = []
    app_module.time = clock
    try:
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause(0)
            # Warm the actual UI's interpolation and trend tracker before editing.
            first_tick = max(0, math.floor((start-30)*10))
            for tick in range(first_tick, math.ceil((start+duration)*10)):
                now = tick/10
                index = bisect.bisect_right(times, now)-1
                clock.now = now
                store.publish_telemetry(snapshots[index], source_name='replay')
                app.refresh_dashboard()
                await pilot.pause(0)
                if now + 1e-6 < math.floor(start*10)/10:
                    continue
                svg = app.export_screenshot(title='FoxDash')
                # Rasterisation only: use the same terminal font as Windows replay.
                svg = re.sub(r'@font-face\s*\{.*?\}', '', svg, flags=re.S)
                svg = svg.replace('Fira Code, monospace', 'Consolas')
                # Rich's Fira Code cell width is 12.2 at 20px; match that
                # advance with Consolas (11px at 20px) when rasterising SVG.
                svg = svg.replace('font-size: 20px', 'font-size: 22.18px')
                root = ET.fromstring(svg)
                ns = {'s':'http://www.w3.org/2000/svg'}
                for glyph in root.findall('.//s:text',ns):
                    # Consolas Bold lacks the rounded box corners used by the
                    # existing mood face. Its regular face supplies the glyphs,
                    # just as terminal font fallback does; keep the original text.
                    if any(c in (glyph.text or '') for c in '\u256d\u256e\u2570\u256f'):
                        glyph.set('style','font-weight: normal')
                terminal = next(g for g in root.findall('s:g', ns) if g.get('clip-path'))
                x,y = map(float,re.search(r'translate\(([^,]+), ([^)]+)\)',terminal.get('transform')).groups())
                clip = root.find('s:defs/s:clipPath/s:rect',ns)
                w,h = float(clip.get('width'))+1,float(clip.get('height'))+1
                # Remove screenshot window chrome by cropping to its terminal viewport.
                root.set('viewBox', f'{x} {y} {w} {h}')
                root.set('width',str(w)); root.set('height',str(h))
                path = work/f'{len(paths):04}.png'
                pending.append(pool.submit(subprocess.run,['magick','-limit','thread','1','-background','#03050a','svg:-',
                    '-resize','1280x768!','-strip',str(path)],input=ET.tostring(root),
                    stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True))
                paths.append(path)
            for future in pending:
                future.result()
    finally:
        pool.shutdown(wait=True)
        app_module.time = real_time
    return paths


def led_annex(dashboard, scene, row, snapshots, times, start):
    """Append a labelled analysis panel; never replace or redraw the dashboard."""
    from PIL import Image, ImageDraw, ImageFont
    im=Image.new('RGB',SIZE['led'],INK)
    im.paste(dashboard,(0,0))
    d=ImageDraw.Draw(im)
    face=Path('C:/Windows/Fonts/consola.ttf')
    if not face.exists():
        face=Path('/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf')
    def text(x,y,value,size=16,colour=TEXT):
        d.text((x,y),str(value),font=ImageFont.truetype(str(face),size),fill=colour)
    d.line([(0,768),(1280,768)],fill=CYAN,width=2)
    text(32,780,scene[1]+' / 2x',21,CYAN)
    s=row['telemetry']
    text(700,784,f'+{row["t"]/PLAYBACK_RATE:04.1f}s | Demand {s["engineDemandProxy"]:.1f}% | Guidance {s["guidanceCorrection"]:+.2f}')
    now=start+row['t']
    for x,key,label,colour in [(32,'efficiencyScore','Efficiency',CYAN),(640,'moodScore','Mechanical comfort',MAGENTA)]:
        text(x,813,f'{label} {s[key]:.1f}/100',17,colour)
        left,right,top,bottom=x+30,x+560,841,900
        for score in (0,50,100):
            y=bottom-score/100*(bottom-top)
            d.line([(left,y),(right,y)],fill='#243140')
            text(x,y-6,score,10,MUTED)
        pts=[]
        for i in range(bisect.bisect_left(times,now-20),bisect.bisect_right(times,now)):
            xx=right-(now-times[i])/20*(right-left)
            yy=bottom-getattr(snapshots[i],key)/100*(bottom-top)
            if pts: pts.append((xx,pts[-1][1]))
            pts.append((xx,yy))
        if pts:
            pts.append((right,pts[-1][1])); d.line(pts,fill=colour,width=2)
        text(left,904,'20 seconds ago',11,MUTED); text(right-25,904,'now',11,MUTED)
    text(32,928,f'24 RGBW pixels | Width {row["width"]:.1f} | Marker {row["position"]+1:.1f}/24',16)
    text(780,928,'CONFIRMED REGEN: AMBER' if s['dpfRegenerationActive'] else 'Colour follows efficiency',16,'#ffa500' if s['dpfRegenerationActive'] else CYAN)
    for i in range(24):
        g,r,b,w=row['usb_grbw'][i*4:i*4+4]
        x=LED_X+i*LED_STEP
        d.rectangle((x,958,x+LED_W,998),fill=monitor_rgb((r,g,b,w)),outline='#334451')
        d.rectangle((x,1024,x+LED_W,1030),fill=monitor_rgb(row['target_rgbw'][i]))
    marker=LED_X+row['position']*LED_STEP+LED_W/2
    d.polygon([(marker-5,948),(marker+5,948),(marker,955)],fill=TEXT)
    text(32,1004,'-1 fewer revs',12,MUTED);text(550,1004,'0 neutral',12,MUTED);text(1075,1004,'more revs +1',12,MUTED)
    assert im.crop((0,0,1280,768)).tobytes()==dashboard.tobytes()
    return im


def encode_variant(out, name, frames, size, frame_count):
    """Stream identical source frames to lossless animated WebP and H.264."""
    proc=subprocess.Popen(['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','rgb24',
        '-s',f'{size[0]}x{size[1]}','-r',str(FPS),'-i','pipe:0','-map','0:v','-an',
        '-c:v','libx264','-crf','18','-preset','fast','-pix_fmt','yuv420p',
        '-map_metadata','-1',str(out/(name+'.mp4')),
        '-map','0:v','-an','-c:v','libwebp_anim','-lossless','1','-compression_level','4',
        '-loop','0','-map_metadata','-1',str(out/(name+'.webp'))],stdin=subprocess.PIPE)
    try:
        for i,frame in enumerate(frames):
            if i==frame_count//2: frame.save(out/(name+'.png'))
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
    assert proc.wait()==0
    assert i+1==frame_count


def verify(out, manifest, snapshots):
    from PIL import Image
    from foxdash_lite.led_app import LedFrameMapper
    from foxdash_lite.runtime_types import DashboardState, EnvironmentSnapshot
    from foxdash_lite.blinkstick_rgbw import BlinkStickProRgbw
    mapper, transport = LedFrameMapper(), BlinkStickProRgbw(24)
    checked, media_frames = 0, 0
    for scene in manifest['scenarios']:
        rows=json.loads(gzip.decompress((out/scene['audit']).read_bytes()))
        for variant in ('standard','led'):
            elapsed=0
            with Image.open(out/f'{variant}-{scene["id"]}.webp') as im:
                assert not im.info.get('exif') and not im.info.get('xmp')
                for i in range(im.n_frames):
                    im.seek(i); im.load()
                    row=rows[round(elapsed*HZ*PLAYBACK_RATE/1000)]
                    frame=im.convert('RGB')
                    dashboard=frame.crop((0,0,1280,768))
                    assert hashlib.sha256(dashboard.tobytes()).hexdigest()==row['dashboard_sha256']
                    if variant=='led':
                        for pixel in range(24):
                            g,r,b,w=row['usb_grbw'][pixel*4:pixel*4+4]
                            assert frame.getpixel((LED_X+pixel*LED_STEP+19,978))==monitor_rgb((r,g,b,w))
                    elapsed+=im.info['duration']
                    media_frames+=1
                assert elapsed==scene['duration_s']*1000,elapsed
                assert frame.size==tuple(SIZE[variant])
        assert len(rows)==scene['source_duration_s']*HZ
        seed=rows[0]['smoothing_seed']
        floating, brightness, previous_mode = seed['rgbw'], seed['brightness'], seed['mode']
        for row in rows:
            assert set(row['telemetry']) == set(FIELDS)
            assert row['telemetry'] == public_telemetry(snapshots[row['poll_index']])
            snap=TelemetrySnapshot(timestamp='relative',sample=1,**row['telemetry'])
            target=mapper.render(DashboardState(snap,EnvironmentSnapshot(),1,'recorded'),now=row['t'])
            assert [list(p) for p in target.frame] == row['target_rgbw']
            assert target.band_width == row['width'] and target.guidance_position == row['position']
            assert target.mode == row['mode']
            transport.set_frame(row['smoothed_rgbw'])
            transport.set_brightness(row['brightness'])
            assert transport.build_frame() == row['usb_grbw']
            assert len(row['usb_grbw']) == 96
            # Independently compute output smoothing from the captured warm seed.
            # Every channel must match exactly after the real byte quantisation.
            tau=.1 if row['mode']=='regen' or previous_mode=='regen' else .22
            alpha=1-math.exp(-1/HZ/tau)
            floating=[[a+(b-a)*alpha for a,b in zip(p,q)] for p,q in zip(floating,row['target_rgbw'])]
            rounded=[[max(0,min(255,round(c))) for c in p] for p in floating]
            assert rounded == row['smoothed_rgbw']
            brightness += (target.brightness-brightness)*(1-math.exp(-1/HZ/.3))
            assert abs(brightness-row['brightness']) < 1e-12
            previous_mode=row['mode']
            checked += 1
        s=[r['telemetry'] for r in rows]
        name=scene['id']
        if name=='cruising':
            assert all(v['drivingState']=='cruise' and v['moodScore']>94 for v in s)
        elif name=='acceleration':
            assert max(v['engineDemandProxy'] for v in s)-s[0]['engineDemandProxy']>50
            assert s[-1]['speed_mph']>s[0]['speed_mph']+15
        elif name=='lugging':
            assert sum(v['drivingState']=='lugging' for v in s)/HZ>5
            assert any(v['guidanceCorrection']==1 for v in s)
        elif name=='fuel-cut':
            assert sum(v['drivingState']=='engine-braking' and v['injFlow']<=.05 for v in s)/HZ>5
            assert all(v['guidanceCorrection']==0 for v in s if v['drivingState']=='engine-braking' and v['injFlow']<=.05)
        elif name=='regeneration':
            assert not s[0]['dpfRegenerationActive'] and s[-1]['dpfRegenerationActive']
    total_duration=sum(s['duration_s'] for s in manifest['scenarios'])
    for variant,size in SIZE.items():
        probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(out/f'foxdash-{variant}.mp4')]))
        stream=probe['streams'][0]
        assert (stream['width'],stream['height'])==size
        assert int(stream['nb_frames'])==total_duration*FPS
        assert abs(float(probe['format']['duration'])-total_duration)<.05
        assert 'creation_time' not in probe['format'].get('tags',{})
    result=dict(verified_led_ticks=checked,verified_lossless_video_frames=media_frames,
                dashboard_compositor_match=True, dashboard_identical_in_both_variants=True,
                smoothing_byte_exact=True,mp4_frames_per_variant=int(total_duration*FPS),
                playback_rate=PLAYBACK_RATE,duration_s=total_duration,status='PASS')
    (out/'verification.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def main():
    # Same colour environment as WebsiteExport.ps1 and the replay launchers.
    os.environ.pop('NO_COLOR',None)
    os.environ['TERM']='xterm-256color'
    os.environ['COLORTERM']='truecolor'
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=ROOT/'article-assets')
    parser.add_argument('--source',type=Path,help='Original capture; otherwise locate it by content hash')
    parser.add_argument('--verify-only',action='store_true')
    args=parser.parse_args()
    if args.source is None:
        args.source=next((p for p in sorted(SOURCE_DIR.glob('psa_raw_blocks_*.csv'))
                          if p.stat().st_size==SOURCE_BYTES and digest(p)==SOURCE_SHA256),None)
        if args.source is None:
            parser.error('Original capture-A is unavailable; supply --source with the matching capture')
    if digest(args.source)!=SOURCE_SHA256:
        parser.error('Source does not match the selected recorded evidence')
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    if args.verify_only:
        manifest=json.loads((out/'manifest.json').read_text())
        assert digest(args.source) == manifest['source_sha256']
        for filename, expected in manifest['production_sha256'].items():
            assert digest(ROOT/filename)==expected, 'Production code has changed; regenerate assets'
        snapshots,_,_=replay(args.source)
        print(verify(out,manifest,snapshots))
        return
    from PIL import Image
    import asyncio
    import shutil
    print('Replaying recorded ELM responses through the current calibrated engine...',flush=True)
    snapshots,times,samples=replay(args.source)
    starts=[math.ceil(times[s[2]]*HZ) for s in SCENES]
    durations=[s[4] for s in SCENES]
    clips=simulate(snapshots,times,starts,durations)
    manifest=dict(title='Teaching a Car to Express Itself',synthetic=False,
        source_sha256=digest(args.source),source_id='capture-A',
        source_poll_count=len(times),code_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        replay_rate=PLAYBACK_RATE,simulation_hz=HZ,video_fps=FPS,size=SIZE,
        duration_s=sum(durations)/PLAYBACK_RATE,scenarios=[],
        production_sha256={str(p.relative_to(ROOT)):digest(p) for p in [
            ROOT/'foxdash_lite/app.py',ROOT/'foxdash_lite/theme.tcss',ROOT/'foxdash_lite/telemetry_engine.py',ROOT/'foxdash_lite/telemetry_calibration.py',
            ROOT/'foxdash_lite/led_app.py',ROOT/'foxdash_lite/blinkstick_rgbw.py',ROOT/'foxdash_lite/psa_protocol.py']})
    for scene,rows,start in zip(SCENES,clips,starts):
        name=scene[0]
        audit=name+'-frames.json.gz'
        print('Rendering '+name,flush=True)
        work=out/'_render-work'/name
        work.mkdir(parents=True,exist_ok=True)
        source_duration=scene[4]
        duration=source_duration/PLAYBACK_RATE
        frame_count=int(duration*FPS)
        paths=asyncio.run(dashboard_frames(snapshots,times,start/HZ,source_duration,work))
        # Each 10 Hz UI frame is held until the next genuine application tick.
        ui_start=math.floor(start/HZ*10)/10
        ui_hashes=[]
        for path in paths:
            with Image.open(path) as ui:
                ui_hashes.append(hashlib.sha256(ui.convert('RGB').tobytes()).hexdigest())
        def ui_index(t):
            return min(len(paths)-1,max(0,math.floor((start/HZ+t-ui_start)*10+1e-6)))
        for row in rows:
            # Evidence for the displayed 25 fps sample at the editorial rate.
            display_t=math.floor(row['t']*HZ/DISPLAY_STEP+1e-6)*DISPLAY_STEP/HZ
            row['dashboard_sha256']=ui_hashes[ui_index(display_t)]
        (out/audit).write_bytes(gzip.compress(json.dumps(rows,separators=(',',':')).encode(),mtime=0))
        def frames(variant):
            for row in rows[::DISPLAY_STEP]:
                with Image.open(paths[ui_index(row['t'])]) as source:
                    ui=source.convert('RGB')
                yield ui if variant=='standard' else led_annex(ui,scene,row,snapshots,times,start/HZ)
        encode_variant(out,'standard-'+name,frames('standard'),SIZE['standard'],frame_count)
        encode_variant(out,'led-'+name,frames('led'),SIZE['led'],frame_count)
        shutil.rmtree(work)
        values=[r['telemetry'] for r in rows]
        manifest['scenarios'].append(dict(id=name,title=scene[1],source_id='capture-A',
            source_duration_s=source_duration,duration_s=duration,
            poll_index_start=rows[0]['poll_index'],poll_index_end=rows[-1]['poll_index'],
            evidence={k:[min(v[k] for v in values),max(v[k] for v in values)] for k in
                ('rpm','speed_mph','engineDemandProxy','efficiencyScore','moodScore','guidanceCorrection','injFlow')},
            state_seconds={state:sum(v['drivingState']==state for v in values)/HZ for state in sorted({v['drivingState'] for v in values})},
            confirmed_regen_seconds=sum(v['dpfRegenerationActive'] for v in values)/HZ,
            webp={v:v+'-'+name+'.webp' for v in ('standard','led')},
            preview={v:v+'-'+name+'.png' for v in ('standard','led')},audit=audit))
    for variant in ('standard','led'):
        concat=out/'concat.tmp.txt'
        concat.write_text('\n'.join("file '"+variant+'-'+s[0]+".mp4'" for s in SCENES))
        run(['ffmpeg','-v','error','-y','-f','concat','-safe','0','-i',str(concat),
             '-c','copy','-map_metadata','-1','-movflags','+faststart',str(out/f'foxdash-{variant}.mp4')])
        concat.unlink()
        for scene in SCENES:
            (out/(variant+'-'+scene[0]+'.mp4')).unlink()
    (out/'_render-work').rmdir()
    manifest['generator_sha256']=digest(Path(__file__))
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(verify(out,manifest,snapshots),flush=True)


if __name__=='__main__':
    main()
