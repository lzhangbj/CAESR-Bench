"""Trusted HTTP forward proxy, reachable only through one exported Unix socket.

Direct guest networking stays disabled. DNS is resolved here, every answer must
be globally routable, and connect uses the checked numeric address (no second
DNS lookup). HTTPS CONNECT is opaque: audit destinations/bytes, not TLS content.
No credentials or environment proxies are consulted. No raw TCP ports besides
80/443, SOCKS, URL credentials, private addresses, or redirects followed here.
"""
import hashlib
import http.client
import ipaddress
import json
from pathlib import Path
import re
import select
import socket
import socketserver
import threading
import time
import urllib.parse


def destination(host, port, blocked=(), resolver=socket.getaddrinfo):
    if type(host) is not str or not host or any(c in host for c in '%/@\\\x00\r\n'):
        raise ValueError('invalid destination')
    host=host.rstrip('.').lower().encode('idna').decode('ascii')
    if len(host)>253 or port not in (80,443):raise ValueError('destination not allowed')
    if any(host==b or host.endswith('.'+b) for b in blocked):raise ValueError('blocked domain')
    if host=='localhost' or host.endswith(('.localhost','.local','.internal','.svc','.cluster.local')):
        raise ValueError('private name')
    records=resolver(host,port,type=socket.SOCK_STREAM)
    if not records:raise ValueError('no addresses')
    for family,kind,protocol,_,address in records:
        ip=ipaddress.ip_address(address[0])
        if (not ip.is_global or ip.is_reserved or ip.is_multicast or ip.is_unspecified
                or (ip.version==4 and (ip in ipaddress.ip_network('192.0.0.0/24') or
                                      ip in ipaddress.ip_network('192.88.99.0/24')))
                or (ip.version==6 and ip.is_site_local)
                or (ip.version==6 and (ip in ipaddress.ip_network('64:ff9b::/96') or
                                      ip in ipaddress.ip_network('64:ff9b:1::/48')))
                or (ip.version==6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))):
            raise ValueError('non-public address')
    return host,records


HOST_PATTERN=r'[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+'


def allowlist_entry(value):
    """Exact lowercase host, or '*.' plus a host (strict subdomains only)."""
    if type(value) is not str or len(value)>253:return False
    return re.fullmatch(HOST_PATTERN,value.removeprefix('*.')) is not None


def allowlisted(host,allowed):
    if not host:return False
    for entry in allowed:
        if entry.startswith('*.'):
            if host.endswith(entry[1:]) and len(host)>len(entry)-1:return True
        elif host==entry:return True
    return False


class Proxy(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
    daemon_threads=True
    block_on_close=False

    def __init__(self,path,audit,*,blocked=(),source_policy=None,allowed=None):
        if source_policy not in (None,'d2'):raise ValueError('unknown source policy')
        # Optional exact-host ALLOWLIST (in-Pod agent harness): HTTPS CONNECT to one of
        # these names, nothing else. It is selected by an explicit argument or by a
        # trusted model-egress.json beside the exported socket, which the unchanged
        # session worker cannot pass. Absent both, the original blocklist behaviour.
        if allowed is None and source_policy is None:
            marker=Path(path).parent/'model-egress.json'
            if marker.is_file():
                value=json.loads(marker.read_text())
                if set(value)!={'schema','allowed_hosts'} or value['schema']!='caesrbench-model-egress-v1':
                    raise ValueError('invalid model egress policy')
                allowed=value['allowed_hosts']
        if allowed is not None:
            if (source_policy is not None or isinstance(allowed,(str,bytes)) or not allowed
                    or any(not allowlist_entry(h) for h in allowed)):
                raise ValueError('exact lowercase allowlist host names required')
            allowed=frozenset(allowed)
        self.allowed=allowed
        self.source_policy=source_policy
        self.blocked=tuple(h.lower().rstrip('.') for h in blocked)
        self.audit_path=Path(audit)
        self.audit_lock=threading.Lock()
        self.audit_failed=False
        self.clients=set();self.clients_lock=threading.Lock()
        self.closing=threading.Event()
        self.slots=threading.BoundedSemaphore(64)
        super().__init__(str(path),Handler)
        Path(path).chmod(0o600)
        self.thread=threading.Thread(target=self.serve_forever,daemon=True)
        self.thread.start()

    def record(self,record):
        # Never record request headers, credentials, URL paths/queries or bodies.
        with self.audit_lock,self.audit_path.open('a') as out:
            out.write(json.dumps(record,sort_keys=True)+'\n')

    def close(self):
        self.closing.set()
        self.shutdown()
        with self.clients_lock:
            for sock in tuple(self.clients):
                try:sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
                sock.close()
        self.server_close();self.thread.join(timeout=2)
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            with self.clients_lock:
                if not self.clients:break
            time.sleep(.01)
        Path(self.server_address).unlink(missing_ok=True)
        with self.clients_lock:return not self.clients and not self.audit_failed


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        if not self.server.slots.acquire(blocking=False):
            self.request.sendall(b'HTTP/1.1 503 Busy\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            return
        event={'time':time.time(),'status':'denied','host':None,'port':None,
               'bytes_to_remote':0,'bytes_to_guest':0,'tls_opaque':False}
        remote=None
        try:
            self.request.settimeout(30)
            with self.server.clients_lock:self.server.clients.add(self.request)
            header=b''
            while b'\r\n\r\n' not in header:
                part=self.request.recv(4096)
                if not part:raise ValueError('incomplete headers')
                header+=part
                if len(header)>65536:raise ValueError('oversized headers')
            headers,body=header.split(b'\r\n\r\n',1)
            lines=headers.decode('ascii').split('\r\n')
            method,target,version=lines[0].split(' ')
            if version not in ('HTTP/1.0','HTTP/1.1'):raise ValueError('HTTP version')
            if method=='CONNECT':
                parts=urllib.parse.urlsplit('//'+target)
                if parts.path or parts.query or parts.fragment:raise ValueError('invalid CONNECT')
                port=parts.port
                if port!=443:raise ValueError('CONNECT requires 443')
            else:
                if method not in ('GET','HEAD','POST','PUT','DELETE','OPTIONS','PATCH'):raise ValueError('HTTP method')
                parts=urllib.parse.urlsplit(target)
                if parts.scheme!='http' or parts.fragment:raise ValueError('absolute HTTP URL required')
                port=parts.port or 80
                if port!=80:raise ValueError('HTTP requires 80')
            if parts.username is not None or parts.password is not None:raise ValueError('URL credentials')
            if getattr(self.server,'allowed',None) is not None:
                event['host']=parts.hostname[:253] if parts.hostname else None
                event['port']=port
                if method!='CONNECT' or not allowlisted((parts.hostname or '').rstrip('.').lower(),self.server.allowed):
                    raise ValueError('destination not in allowlist')
            if self.server.source_policy=='d2':
                from caesrbench.runtime.source_policy import protected_host,serve_fetch
                if parts.hostname=='caesrbench-fetch.invalid':
                    if method not in ('GET','HEAD') or parts.path!='/fetch' or body:raise ValueError('invalid broker request')
                    query=urllib.parse.parse_qs(parts.query,strict_parsing=True)
                    if set(query)!={'url'} or len(query['url'])!=1:raise ValueError('invalid broker parameters')
                    ranges=[]
                    for line in lines[1:]:
                        name,sep,value=line.partition(':')
                        if not sep:raise ValueError('header syntax')
                        key=name.lower()
                        if key in ('content-length','transfer-encoding','upgrade'):raise ValueError('broker body forbidden')
                        if key=='range':ranges.append(value.strip())
                    if len(ranges)>1:raise ValueError('duplicate range')
                    serve_fetch(self.request,self.server,method,query['url'][0],ranges[0] if ranges else None,event)
                    return
                if parts.hostname and protected_host(parts.hostname):raise ValueError('shared host requires URL broker')
                if method=='CONNECT':
                    try:ipaddress.ip_address(parts.hostname)
                    except ValueError:pass
                    else:raise ValueError('literal IP tunnels forbidden')
            event['host']=parts.hostname[:253] if parts.hostname else None
            event['port']=port
            host,records=destination(parts.hostname,port,self.server.blocked)
            event.update(host=host,port=port,method=method,tls_opaque=method=='CONNECT')
            for family,kind,protocol,_,address in records:
                remote=socket.socket(family,kind,protocol);remote.settimeout(20)
                try:remote.connect(address);break
                except OSError:remote.close();remote=None
            if remote is None:raise OSError('connect failed')
            with self.server.clients_lock:
                if self.server.closing.is_set():raise OSError('proxy closing')
                self.server.clients.add(remote)
            if method=='CONNECT':
                self.request.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                if self.server.source_policy=='d2' or getattr(self.server,'allowed',None) is not None:
                    from caesrbench.runtime.source_policy import tls_client_name
                    while (name:=tls_client_name(body)) is None:
                        chunk=self.request.recv(16384)
                        if not chunk:raise ValueError('incomplete TLS hello')
                        body+=chunk
                    if name!=host:raise ValueError('TLS name differs from tunnel host')
                if body:remote.sendall(body)
                event['bytes_to_remote']=len(body)
            else:
                # One plaintext request per connection. Drop client hop-by-hop
                # headers and forbid ambiguous framing/smuggling; no pipelining.
                fields=[];length=None
                for line in lines[1:]:
                    name,sep,value=line.partition(':')
                    if not sep or not re.fullmatch(r'[A-Za-z0-9-]+',name):raise ValueError('header syntax')
                    key=name.lower()
                    if key in ('transfer-encoding','upgrade'):raise ValueError('unsupported framing')
                    if key=='content-length':
                        if length is not None or not value.strip().isdigit():raise ValueError('content length')
                        length=int(value.strip())
                    if key not in ('host','connection','proxy-connection','proxy-authorization','keep-alive'):
                        fields.append(name+':'+value)
                length=length or 0
                if len(body)>length:raise ValueError('pipelined request')
                path=parts.path or '/'
                if parts.query:path+='?'+parts.query
                authority='['+host+']' if ':' in host else host
                outgoing=('\r\n'.join([method+' '+path+' HTTP/1.1','Host: '+authority,
                                      'Connection: close',*fields])+'\r\n\r\n').encode('ascii')
                remote.sendall(outgoing+body)
                event['bytes_to_remote']=len(outgoing)+len(body)
                remaining=length-len(body)
                while remaining:
                    chunk=self.request.recv(min(65536,remaining))
                    if not chunk:raise ValueError('short request body')
                    remote.sendall(chunk);remaining-=len(chunk);event['bytes_to_remote']+=len(chunk)
            event['status']='allowed';event['resolved_ip']=remote.getpeername()[0]
            while True:
                readers=[remote,self.request] if method=='CONNECT' else [remote]
                # Model streams can be quiet longer than pip downloads; allowlist mode only.
                ready,_,_=select.select(readers,[],[],60 if getattr(self.server,'allowed',None) is None else 900)
                if not ready:break
                for source in ready:
                    chunk=source.recv(65536)
                    if not chunk:return
                    target_socket=remote if source is self.request else self.request
                    target_socket.sendall(chunk)
                    event['bytes_to_remote' if source is self.request else 'bytes_to_guest']+=len(chunk)
        except (ValueError,UnicodeError,OSError,http.client.HTTPException) as exc:
            event['error_type']=type(exc).__name__
            try:self.request.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            except OSError:pass
        finally:
            if remote is not None:remote.close()
            try:self.server.record(event)
            except OSError:self.server.audit_failed=True
            finally:
                with self.server.clients_lock:
                    self.server.clients.discard(self.request);self.server.clients.discard(remote)
                self.server.slots.release()
