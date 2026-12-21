"""Bounded native stopped submission transfer using the existing trusted codec."""
from __future__ import annotations
import base64
from pathlib import Path
import tempfile

from .schema import ContractError
from .lifecycle import CandidateSubmissionError


async def collect_submission(sandbox,destination,protection,*,freeze=True):
    try:return await _collect_submission(sandbox,destination,protection,freeze=freeze)
    except CandidateSubmissionError:
        raise
    except BaseException:
        sandbox.clean=False
        raise


async def _collect_submission(sandbox,destination,protection,*,freeze):
    from caesrbench.runtime import artifact_transport as transfer,compressed_artifact as packed
    from caesrbench.runtime.kubernetes_backend import InvalidArtifact
    if any(v is None for v in (protection.max_bytes,protection.max_entries,protection.max_metadata_bytes)):
        raise ContractError('Native C3 submission transfer requires finite protections')
    async with sandbox._lock:
        if sandbox.closed or not sandbox.clean or getattr(sandbox,'_artifact_frozen',False):
            raise ContractError('Native submission snapshot transport is not clean')
        result=await sandbox._rpc(dict(op='artifact-collect-packed-begin',source='submission',freeze=freeze,
            paged_inventory=True,snapshot_id=None,validate_submission=False,
            **({'candidate_recovery':True} if not freeze else {})),120)
        if result.get('status')=='invalid_artifact':
            if (not freeze and result.get('rejection_kind')=='candidate_structure'
                    and result.get('snapshot_cleanup_confirmed') is True):
                raise CandidateSubmissionError('Native C3 candidate structure rejected')
            raise InvalidArtifact('Native C3 submission snapshot failed')
        if result.get('status')!=('frozen' if freeze else 'snapshotted'):
            raise ContractError('Native C3 snapshot state differs from requested operation')
        if freeze:sandbox._artifact_frozen=True
        descriptor=result['inventory']
        if type(descriptor.get('bytes')) is not int or not 0<descriptor['bytes']<=protection.max_metadata_bytes:
            raise ContractError('Native C3 inventory exceeds its transfer protection')
        with tempfile.TemporaryDirectory(prefix='c3-submission-',dir=sandbox.directory) as tmp:
            async def receive(path,receipt,kind=None):
                path.touch(mode=0o600);offset=0
                while offset<receipt['bytes']:
                    request=dict(op='artifact-collect-packed-chunk',id=result['id'],offset=offset)
                    if kind is not None:request['kind']=kind
                    response=await sandbox._rpc(request,30);encoded=response['data']
                    if type(encoded) is not str or len(encoded)>4*((packed.CHUNK_BYTES+2)//3):
                        raise ContractError('Native C3 transfer chunk exceeds its bound')
                    block=base64.b64decode(encoded,validate=True)
                    packed.append_wire(path,receipt,offset,block);offset+=len(block)
            inventory=Path(tmp)/'inventory.json'
            await receive(inventory,descriptor,'inventory')
            manifest=packed.read_inventory(inventory,descriptor)
            if len(manifest)>protection.max_entries or sum(r['bytes'] for r in manifest.values())>protection.max_bytes:
                raise ContractError('Native C3 submission exceeds the original transfer protection')
            receipt=packed.validate_receipt(result['transport'],manifest)
            if receipt['bytes']>protection.max_bytes+protection.max_bytes//1000+1024**2:
                raise ContractError('Native C3 compressed transfer exceeds its bound')
            wire=Path(tmp)/'payload.gz';await receive(wire,receipt)
            packed.unpack(wire,destination,manifest,receipt)
        released=await sandbox._rpc(dict(op='artifact-collect-end',id=result['id']),30)
        if released.get('status')!='released':
            raise ContractError('Native C3 snapshot cleanup unconfirmed')
        sandbox._record('c3-agent-submission.json',result)
        return result
