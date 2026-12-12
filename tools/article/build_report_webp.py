"""Join the verified LED clips into the website's animated report.webp.

Run after generate_lightbar_demo.py; accepts --assets and --out overrides.
The output is lossless, loops continuously and carries no journey metadata.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--assets', type=Path, default=ROOT/'article-assets')
    parser.add_argument('--out', type=Path, default=ROOT/'images/simulator/report.webp')
    args = parser.parse_args()
    manifest = json.loads((args.assets/'manifest.json').read_text())
    assert json.loads((args.assets/'verification.json').read_text())['status'] == 'PASS'
    fps = manifest['video_fps']
    width, height = manifest['size']['led']
    hashes = []
    proc = subprocess.Popen([
        'ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
        '-s', f'{width}x{height}', '-r', str(fps), '-i', 'pipe:0', '-an',
        '-c:v', 'libwebp_anim', '-lossless', '1', '-compression_level', '4',
        '-loop', '0', '-map_metadata', '-1', str(args.out),
    ], stdin=subprocess.PIPE)
    try:
        for scene in manifest['scenarios']:
            with Image.open(args.assets/scene['webp']['led']) as clip:
                for index in range(clip.n_frames):
                    clip.seek(index)
                    data = clip.convert('RGB').tobytes()
                    repeats = round(clip.info['duration']*fps/1000)
                    assert repeats*1000 == clip.info['duration']*fps
                    for _ in range(repeats):
                        hashes.append(hashlib.sha256(data).hexdigest())
                        proc.stdin.write(data)
    finally:
        proc.stdin.close()
    assert proc.wait() == 0
    assert len(hashes) == round(manifest['duration_s']*fps)
    elapsed = 0
    with Image.open(args.out) as result:
        assert result.size == (width, height) and result.info['loop'] == 0
        assert not result.info.get('exif') and not result.info.get('xmp')
        for index in range(result.n_frames):
            result.seek(index)
            actual = hashlib.sha256(result.convert('RGB').tobytes()).hexdigest()
            repeats = round(result.info['duration']*fps/1000)
            start = round(elapsed*fps/1000)
            assert hashes[start:start+repeats] == [actual]*repeats
            elapsed += result.info['duration']
        assert elapsed == manifest['duration_s']*1000
        print(f'PASS: animated WebP, {result.n_frames} frames, {elapsed/1000:g}s, {width}x{height}; all pixels match verified LED clips.')


if __name__ == '__main__':
    main()
