"""Resolve pinned Fetch inputs in the repository or flat private simulator staging."""
from pathlib import Path
import hashlib,json
ROOT=Path(__file__).resolve().parents[4]

def resolve():
    staged=Path(__file__).with_name('assets')
    root=staged if (staged/'fetch.urdf').is_file() else ROOT/'data/c3/assets/fetch'
    if not (root/'import.xml').is_file():raise FileNotFoundError('Pinned Fetch import.xml is missing')
    manifest=json.loads((root/'manifest.json').read_text())
    for item in manifest['files']:
        rel=item['file'].removeprefix('source/');path=root/rel
        if not path.is_file():path=root/Path(rel).name
        if hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']:raise ValueError('Fetch asset digest mismatch: '+rel)
    return root

def staging_files():
    root=resolve();files=[p for p in root.rglob('*') if p.is_file()]
    if len({p.name for p in files})!=len(files):raise ValueError('Duplicate Fetch asset basenames')
    out={p.name:p for p in files}
    archive=root/'fetch_visuals_blender453.zip' if (root/'fetch_visuals_blender453.zip').is_file() else ROOT/'data/c3/assets/fetch/fetch_visuals_blender453.zip'
    if archive.is_file():out[archive.name]=archive
    font=root/'DejaVuSans-Bold.ttf' if (root/'DejaVuSans-Bold.ttf').is_file() else Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')
    out[font.name]=font
    license=root/'DejaVu-COPYRIGHT' if (root/'DejaVu-COPYRIGHT').is_file() else Path('/usr/share/doc/fonts-dejavu-core/copyright')
    if license.is_file():out['DejaVu-COPYRIGHT']=license
    surfaces=Path(__file__).with_name("visual_assets")
    if surfaces.is_dir():
        out.update({p.name:p for p in surfaces.glob("*.png")})
        cache=surfaces/'realism_irradiance.blend'
        if cache.is_file():out[cache.name]=cache
    return out


def visual_directory(destination):
    import zipfile
    archive=resolve()/'fetch_visuals_blender453.zip'
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        if any(Path(n).name!=n for n in z.namelist()):raise ValueError('Visual bundle must contain only basenames')
        z.extractall(destination)
    for name,digest in json.loads((destination/'manifest.json').read_text()).items():
        if hashlib.sha256((destination/name).read_bytes()).hexdigest()!=digest:raise ValueError('Visual digest mismatch')
    return destination.resolve()
