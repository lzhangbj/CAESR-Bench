"""Fetch permitted shared-host model assets through the D2 URL-aware broker.

Example: python -m caesrbench.runtime.source_fetch https://huggingface.co/ORG/MODEL/resolve/main/config.json --output config.json
Direct downloads from protected shared hosts are disabled. GET/HEAD and a single
byte Range are supported; each response is limited to 2 GiB. No credentials are
sent upstream. General nonshared package hosts continue to use the normal proxy.
"""
import argparse
import json
import os
from pathlib import Path
import urllib.parse
import urllib.request


def fetch(url,output=None,*,head=False,byte_range=None):
    proxy=os.environ.get('http_proxy') or os.environ.get('HTTP_PROXY')
    if not proxy:raise ValueError('development HTTP proxy is required')
    endpoint='http://caesrbench-fetch.invalid/fetch?'+urllib.parse.urlencode({'url':url})
    request=urllib.request.Request(endpoint,method='HEAD' if head else 'GET')
    if byte_range:request.add_header('Range',byte_range)
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({'http':proxy}))
    # A failed or truncated response never replaces the requested output file.
    temporary=None
    try:
        with opener.open(request,timeout=320) as response:
            metadata={'status':response.status,'content_length':response.headers.get('Content-Length'),
                      'content_range':response.headers.get('Content-Range')}
            if head:return metadata
            if output is None:raise ValueError('output is required for GET')
            destination=Path(output)
            import tempfile
            with tempfile.NamedTemporaryFile(dir=destination.parent,prefix='.source-fetch-',delete=False) as stream:
                temporary=Path(stream.name);count=0
                while True:
                    chunk=response.read(65536)
                    if not chunk:break
                    count+=len(chunk)
                    if count>2*1024**3:raise ValueError('response exceeds byte bound')
                    stream.write(chunk)
            os.replace(temporary,destination);temporary=None
            return dict(metadata,bytes=count)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('url');p.add_argument('--output');p.add_argument('--head',action='store_true');p.add_argument('--range',dest='byte_range');a=p.parse_args()
    try:print(json.dumps(fetch(a.url,a.output,head=a.head,byte_range=a.byte_range)))
    except Exception as exc:raise SystemExit('Fetch failed: '+type(exc).__name__) from None
