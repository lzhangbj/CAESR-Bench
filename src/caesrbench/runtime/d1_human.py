"""Controller-only generic model provisioning and accepted artifact binding."""
import hashlib
from pathlib import Path
from caesrbench.domains.human_schema import MODEL_HASHES
from caesrbench.domains.human_capture import BODY_BYTES


def verify_models(root):
    root=Path(root)
    names={f'SMPLX_{key.upper()}.npz' for key in MODEL_HASHES}
    if root.is_symlink() or not root.is_dir() or {p.name for p in root.iterdir()}!=names:
        raise ValueError('Model directory must contain only the three pinned generic NPZ models')
    for key,digest in MODEL_HASHES.items():
        p=root/f'SMPLX_{key.upper()}.npz'
        if p.is_symlink() or not p.is_file() or p.stat().st_size>128*1024**2:
            raise ValueError('Invalid generic model file')
        h=hashlib.sha256()
        with p.open('rb') as f:
            for chunk in iter(lambda:f.read(1024**2),b''):h.update(chunk)
        if h.hexdigest()!=digest:raise ValueError('Generic model hash mismatch')
    return root


def accepted_body_hash(submission):
    p=Path(submission)/'bodies.json'
    if not p.exists():return None
    if p.is_symlink() or not p.is_file():raise ValueError('Unsafe accepted body artifact')
    with p.open('rb') as f:data=f.read(BODY_BYTES+1)
    if len(data)>BODY_BYTES:return None
    return hashlib.sha256(data).hexdigest()
