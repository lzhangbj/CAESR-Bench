# Reading image previews

The original observations remain unchanged in /public/observations. Some D1.3
and D1.5 observations exceed 1 MiB. View images with your own file or image
viewing tool, using derived RGB PNG viewing previews (at most 512 pixels per
side and 1 MiB) of large images. Originals remain unchanged. Animations and
scientific high-bit-depth images require explicit preparation.
For custom detail crops or reusable viewing copies, use a shell command and Pillow:

```sh
python3 - <<'PYTHON'
from pathlib import Path
from PIL import Image
output = Path('/work/previews')
output.mkdir(parents=True, exist_ok=True)
for source in sorted(Path('/public/observations').glob('*.png')):
    with Image.open(source) as original:
        preview = original.convert('RGB')
        preview.thumbnail((512, 512))
        clean = Image.new('RGB', preview.size)
        clean.paste(preview)
        target = output / source.name
        clean.save(target, format='PNG')
        assert target.stat().st_size <= 1024 * 1024
        print(target)
PYTHON
```

View a resulting /work/previews path with your file or image viewing tool. These are derived viewing
copies, not replacement observations or scientific evidence. Keep original
image IDs, dimensions and camera conventions when fitting and submitting.
The full-resolution originals remain available for programmatic analysis.
You may also crop an original into small RGB PNG viewing copies for detail.
