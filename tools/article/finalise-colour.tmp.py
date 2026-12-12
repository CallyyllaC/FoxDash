import hashlib,json,re
from pathlib import Path
root=Path('.').resolve(); base=root/'article-assets'; stage=(base/'colour-refresh.tmp').resolve()
assert stage.parent==base
m=json.loads((stage/'manifest.json').read_text()); v=json.loads((stage/'verification.json').read_text())
assert v['status']=='PASS' and m['code_commit'].startswith('dd50c9c')
for name,expected in m['production_sha256'].items():
 assert hashlib.sha256((root/name).read_bytes()).hexdigest()==expected
report=stage/'report.webp'
assert report.is_file()
from PIL import Image
with Image.open(report) as im:
 assert im.is_animated and im.size==(1280,1040) and im.info['loop']==0
 count=im.n_frames
s=(base/'README.md').read_text()
s=s.replace('The LED edition appends an analysis panel beneath the same application pixels.', 'The LED edition appends an analysis panel beneath the same application pixels. This colour refresh uses production commit `dd50c9c`: steady efficiency renders purple on both band and marker; low efficiency remains red and confirmed regeneration remains amber.')
s=s.replace('- `verification.json`: completed automated verification results.', '- `verification.json`: completed automated verification results.\n- `images/simulator/report.webp` in the repository: the complete looping 42-second LED edition, rebuilt losslessly from the verified clips at the existing website path.')
s=s.replace('python tools/article/generate_lightbar_demo.py --verify-only', 'python tools/article/generate_lightbar_demo.py --verify-only\npython tools/article/build_report_webp.py')
s=s.replace('**182 tests**','**184 tests**')
s += f'\nWebsite animation refresh: **{count:,} frames**, 1280 x 1040, 42 seconds, continuous loop. Every decoded frame was checked against the verified LED clips. No EXIF/XMP is retained.\n'
(stage/'README.md').write_text(s)
report.replace(root/'images/simulator/report.webp')
for p in list(stage.iterdir()):
 assert p.is_file()
 p.replace(base/p.name)
stage.rmdir()
(base/'report-before.tmp.png').unlink()
print(f'Replaced existing images/simulator/report.webp ({count} animated frames) and refreshed article MP4s/clips.')
