"""D2 official-source URL policy and bounded HTTPS fetch broker.

This protects enumerated official endpoints, not arbitrary mirrors or rehosting.
Shared hosts have no opaque CONNECT escape; model downloads use checked redirects.
"""
import hashlib
import http.client
import re
import socket
import ssl
import time
import threading
from urllib.parse import urlsplit,unquote,urljoin

SHARED_SUFFIXES=('huggingface.co','hf.co','googleapis.com','storage.cloud.google.com',
                 'amazonaws.com','cloudfront.net','download.is.tue.mpg.de')
CDN_SUFFIXES=('hf.co','cdn-lfs.huggingface.co','cdn-lfs-us-1.huggingface.co',
              'cdn-lfs-eu-1.huggingface.co')
MAX_BYTES=2*1024**3
MAX_SECONDS=300


def suffix(host,names):
    return any(host==s or host.endswith('.'+s) for s in names)


def protected_host(host):
    return suffix(host.lower().rstrip('.'),SHARED_SUFFIXES)


def checked_url(url,*,redirect=False):
    if type(url) is not str or len(url)>16384 or any(ord(c)<33 or ord(c)>126 for c in url) or '\\' in url:
        raise ValueError('invalid fetch URL')
    p=urlsplit(url)
    if p.scheme!='https' or p.username is not None or p.password is not None or p.fragment or p.port not in (None,443):
        raise ValueError('HTTPS URL without credentials required')
    host=(p.hostname or '').lower().rstrip('.')
    if not host or '%' in host:raise ValueError('invalid fetch host')
    path=p.path or '/';query=p.query
    for _ in range(5):
        decoded=unquote(path,errors='strict');dq=unquote(query,errors='strict')
        if decoded==path and dq==query:break
        path,query=decoded,dq
    if '%' in path or '%' in query or '\\' in path or any(ord(c)<32 for c in path+query):
        raise ValueError('ambiguous URL encoding')
    segments=path.lower().split('/')
    if any(s in ('.','..') for s in segments):raise ValueError('ambiguous URL path')
    normalized='/'.join(s for s in segments if s)
    if suffix(host,('download.is.tue.mpg.de',)):raise ValueError('official dataset host blocked')
    # Match the official repository identity across API/resolve/tree forms;
    # ordinary model names such as Snowflake/arctic-embed remain accessible.
    if suffix(host,('huggingface.co','hf.co')):
        identity=normalized+'?'+query.lower()
        if re.search(r'(?:^|[/=?&])jyun-ting/harmony4d(?:\.git)?(?:[/&?]|$)',identity):
            raise ValueError('official dataset endpoint blocked')
    if suffix(host,('googleapis.com','storage.cloud.google.com')):
        if any(prefix in host+' '+normalized+' '+query.lower() for prefix in ('waymo_open_dataset','waymo-open-dataset')):
            raise ValueError('official dataset bucket blocked')
    if suffix(host,('amazonaws.com','cloudfront.net')):
        if any(s.startswith(('waymo_open_dataset','waymo-open-dataset')) for s in segments) or host.startswith(('waymo_open_dataset','waymo-open-dataset')):
            raise ValueError('official dataset bucket blocked')
        if any(s.startswith(('cdn-lfs','huggingface')) for s in host.split('.')) and not redirect:
            raise ValueError('HF CDN requires approved origin redirect')
    if suffix(host,CDN_SUFFIXES) and host not in ('hf.co',) and not redirect:
        raise ValueError('CDN requires an approved origin redirect')
    if not redirect and not suffix(host,('huggingface.co','hf.co','googleapis.com','storage.cloud.google.com','amazonaws.com','cloudfront.net')):
        raise ValueError('broker origin not supported')
    if redirect and not suffix(host,SHARED_SUFFIXES):
        raise ValueError('redirect outside approved download hosts')
    return host,p.path or '/',p.query


def range_header(value):
    if value is None:return None
    if not re.fullmatch(r'bytes=\d+-\d*',value):raise ValueError('single byte range required')
    start,end=value[6:].split('-');start=int(start)
    if start>2**63-1 or (end and (int(end)<start or int(end)>2**63-1 or int(end)-start+1>MAX_BYTES)):
        raise ValueError('invalid bounded range')
    return value


def open_checked(url,method,headers,server,*,deadline=None):
    from caesrbench.runtime.development_proxy import destination
    host,path,query=checked_url(url,redirect=True)
    host,records=destination(host,443,server.blocked)
    raw=None;secured=None;timer=None
    deadline=deadline or time.monotonic()+MAX_SECONDS
    def interrupt():
        for current in (secured,raw):
            if current is not None:
                try:current.shutdown(socket.SHUT_RDWR)
                except OSError:pass
    try:
        if time.monotonic()>=deadline:raise OSError('broker deadline')
        timer=threading.Timer(deadline-time.monotonic(),interrupt)
        timer.daemon=True;timer.start()
        for family,kind,protocol,_,address in records:
            if time.monotonic()>=deadline:raise OSError('broker deadline')
            raw=socket.socket(family,kind,protocol)
            raw.settimeout(min(20,max(.001,deadline-time.monotonic())))
            with server.clients_lock:
                if server.closing.is_set():raise OSError('proxy closing')
                server.clients.add(raw)
            try:raw.connect(address);break
            except OSError:
                raw.close()
                with server.clients_lock:server.clients.discard(raw)
                raw=None
        if raw is None:raise OSError('connect failed')
        # Publish the TLS socket before its blocking handshake so teardown and
        # the absolute timer can interrupt that phase too.
        secured=ssl.create_default_context().wrap_socket(raw,server_hostname=host,do_handshake_on_connect=False)
        with server.clients_lock:
            server.clients.discard(raw);server.clients.add(secured)
            if server.closing.is_set():raise OSError('proxy closing')
        if time.monotonic()>=deadline:raise OSError('broker deadline')
        secured.do_handshake()
        connection=http.client.HTTPSConnection(host,timeout=20);connection.sock=secured
        original_close=connection.close
        def close():
            timer.cancel();original_close()
        connection.close=close
        connection.request(method,path+('?' +query if query else ''),headers=headers)
        response=connection.getresponse()
        return connection,response,secured
    except BaseException:
        if timer is not None:timer.cancel()
        if secured is not None:secured.close()
        if raw is not None:raw.close()
        with server.clients_lock:server.clients.discard(raw);server.clients.discard(secured)
        raise


def _serve_fetch(request,server,method,url,byte_range,event,opener=open_checked):
    if method not in ('GET','HEAD'):raise ValueError('broker GET/HEAD only')
    byte_range=range_header(byte_range)
    event['broker']=True
    if type(url) is str:
        candidate_host=urlsplit(url).hostname
        if candidate_host and len(candidate_host)<=253 and protected_host(candidate_host):
            event.update(host=candidate_host.lower().rstrip('.'),port=443,method=method,tls_opaque=False)
    checked_url(url)
    headers={'User-Agent':'CaesrBench-D2-fetch/1','Accept-Encoding':'identity','Connection':'close'}
    if byte_range:headers['Range']=byte_range
    deadline=time.monotonic()+MAX_SECONDS;digest=hashlib.sha256();count=0
    for hop in range(6):
        if time.monotonic()>deadline or server.closing.is_set():raise OSError('broker deadline')
        host,_,_=checked_url(url,redirect=hop>0)
        event.update(host=host,port=443,method=method,tls_opaque=False,broker=True,redirects=hop)
        connection,response,tracked=opener(url,method,headers,server)
        try:
            if response.status in (301,302,303,307,308):
                if hop==5:raise ValueError('too many redirects')
                locations=response.headers.get_all('Location',[])
                if len(locations)!=1:raise ValueError('invalid redirect')
                url=urljoin(url,locations[0]);checked_url(url,redirect=True)
                continue
            lengths=response.headers.get_all('Content-Length',[])
            if lengths and response.getheader('Transfer-Encoding'):raise ValueError('ambiguous upstream framing')
            if len(lengths)>1 or (lengths and (not lengths[0].isdigit() or (method!='HEAD' and int(lengths[0])>MAX_BYTES))):
                raise ValueError('response exceeds bound or ambiguous length')
            if response.getheader('Content-Encoding','identity').lower()!='identity':raise ValueError('encoded response forbidden')
            if response.status not in (200,206):raise ValueError('upstream fetch failed')
            encodings=response.headers.get_all('Transfer-Encoding',[])
            if len(encodings)>1 or (encodings and encodings[0].lower()!='chunked'):
                raise ValueError('unsupported upstream transfer encoding')
            ranges=response.headers.get_all('Content-Range',[])
            if len(ranges)>1:raise ValueError('ambiguous response range')
            content_range=ranges[0] if ranges else None
            match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+|\*)',content_range or '')
            if response.status==206:
                if byte_range is None or match is None:raise ValueError('unsolicited or invalid response range')
                start,end=int(match[1]),int(match[2]);total=match[3]
                requested_start,requested_end=byte_range[6:].split('-')
                if end<start or start!=int(requested_start) or (requested_end and end>int(requested_end)) or (total!='*' and end>=int(total)):
                    raise ValueError('response range does not match request')
                if lengths and int(lengths[0])!=end-start+1:raise ValueError('range length mismatch')
            elif content_range is not None:raise ValueError('unexpected response range')
            # The broker terminates HTTPS and never forwards location/cookies or
            # authorization headers. Its response has unambiguous local framing.
            fields=[f'HTTP/1.1 {response.status} OK','Connection: close','Content-Type: application/octet-stream']
            if content_range:fields.append('Content-Range: '+content_range)
            if method=='HEAD':fields.append('Content-Length: '+(lengths[0] if lengths else '0'))
            else:fields.append('Transfer-Encoding: chunked')
            request.sendall(('\r\n'.join(fields)+'\r\n\r\n').encode('ascii'))
            if method=='GET':
                while True:
                    if time.monotonic()>deadline or server.closing.is_set():raise OSError('broker deadline')
                    chunk=response.read(65536)
                    if not chunk:break
                    count+=len(chunk)
                    if count>MAX_BYTES:raise ValueError('response exceeds byte bound')
                    digest.update(chunk);request.sendall(f'{len(chunk):x}\r\n'.encode()+chunk+b'\r\n')
                    event['bytes_to_guest']=count
                if lengths and count!=int(lengths[0]):raise ValueError('short upstream response')
                if response.status==206 and count!=int(match[2])-int(match[1])+1:raise ValueError('short ranged response')
                request.sendall(b'0\r\n\r\n')
            event.update(status='allowed',bytes_to_guest=count,sha256=digest.hexdigest() if method=='GET' else None)
            return
        finally:
            try:connection.close()
            finally:
                with server.clients_lock:server.clients.discard(tracked)


def serve_fetch(request,server,method,url,byte_range,event,opener=open_checked):
    # Socket timeouts alone do not cap a peer that trickles one byte just before
    # each timeout. Interrupt this fetch's sockets at an absolute deadline.
    owned=[request];lock=threading.Lock();expired=threading.Event();deadline=time.monotonic()+MAX_SECONDS
    def expire():
        expired.set()
        with lock:
            for tracked in owned:
                if tracked is not None and hasattr(tracked,'shutdown'):
                    try:tracked.shutdown(socket.SHUT_RDWR)
                    except OSError:pass
    def timed_open(*args):
        if expired.is_set():raise OSError('broker deadline')
        result=opener(*args,deadline=deadline) if opener is open_checked else opener(*args)
        with lock:
            owned.append(result[2])
            if expired.is_set():
                try:result[0].close()
                finally:
                    with server.clients_lock:server.clients.discard(result[2])
                raise OSError('broker deadline')
        return result
    timer=threading.Timer(MAX_SECONDS,expire);timer.daemon=True;timer.start()
    try:return _serve_fetch(request,server,method,url,byte_range,event,timed_open)
    finally:timer.cancel()


def tls_client_name(data):
    """Read only the initial TLS ClientHello SNI, without decrypting traffic.

    Return None until complete. Reject ECH and absent/ambiguous names: opaque
    aliases must not turn an unprotected CONNECT host into a protected service.
    """
    if len(data)>65536:raise ValueError('oversized TLS hello')
    handshake=bytearray();offset=0
    while len(data)-offset>=5:
        kind=data[offset];major=data[offset+1];length=int.from_bytes(data[offset+3:offset+5],'big')
        if kind!=22 or major!=3 or length>18432:raise ValueError('TLS ClientHello required')
        if len(data)-offset<5+length:return None
        handshake.extend(data[offset+5:offset+5+length]);offset+=5+length
        if len(handshake)<4:continue
        if handshake[0]!=1:raise ValueError('TLS ClientHello required')
        size=int.from_bytes(handshake[1:4],'big')
        if size>65532:raise ValueError('oversized TLS hello')
        if len(handshake)<4+size:continue
        hello=bytes(handshake[4:4+size]);pos=34
        def take(n):
            nonlocal pos
            if pos+n>len(hello):raise ValueError('truncated TLS hello')
            result=hello[pos:pos+n];pos+=n;return result
        take(take(1)[0]);take(int.from_bytes(take(2),'big'));take(take(1)[0])
        extensions=take(int.from_bytes(take(2),'big'))
        if pos!=len(hello):raise ValueError('trailing TLS hello data')
        position=0;names=[];seen=set()
        while position<len(extensions):
            if position+4>len(extensions):raise ValueError('invalid TLS extension')
            tag=int.from_bytes(extensions[position:position+2],'big');n=int.from_bytes(extensions[position+2:position+4],'big');position+=4
            if tag in seen or position+n>len(extensions):raise ValueError('invalid TLS extension')
            seen.add(tag);value=extensions[position:position+n];position+=n
            if tag==65037:raise ValueError('encrypted ClientHello unsupported')
            if tag==0:
                if len(value)<2 or int.from_bytes(value[:2],'big')!=len(value)-2:raise ValueError('invalid SNI list')
                p=2
                while p<len(value):
                    if p+3>len(value):raise ValueError('invalid SNI')
                    kind=value[p];l=int.from_bytes(value[p+1:p+3],'big');p+=3
                    if kind!=0 or p+l>len(value):raise ValueError('invalid SNI')
                    names.append(value[p:p+l].decode('ascii').lower().rstrip('.'));p+=l
        if len(names)!=1 or not names[0]:raise ValueError('one clear SNI required')
        return names[0]
    return None
