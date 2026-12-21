"""Trusted HTTPS CONNECT egress proxy for the agent Pod (standard library only).

Runs in its own Pod; the agent reaches it by Pod IP through ``HTTPS_PROXY``.
Only ``CONNECT <host>:443`` to an exact lower-case allowlisted host name is
relayed. The proxy resolves the name itself, refuses non-public addresses,
connects to the checked numeric address (no second lookup), answers 200, then
requires the TLS ClientHello SNI to equal the CONNECT host before any byte
reaches the remote. Everything else is refused: plain HTTP methods, other
ports, IP literals, unknown hosts. TLS stays opaque; one JSON line per request
(time, client, host, port, decision, reason, bytes up/down, duration) goes to
the access log. Headers, URLs and bodies are never logged.

Session cutoff: after the cutoff time every CONNECT is refused
(``session cutoff passed``) and open tunnels are closed, so an agent left
running by a dead controller stops reaching the model API. A default cutoff
(``--default-cutoff-seconds`` after the proxy started) always applies. The
controller may move it once, never later than the default, by creating the
request file (``--cutoff-request``, JSON ``{"remaining_s": x, "written_epoch": t}``,
both in this container's clock) through ``kubectl exec`` into this container;
the proxy answers in ``--cutoff-ack``. Those files live in the proxy's private
memory volume: the agent Pod can only open TCP to the proxy port, which carries
nothing but CONNECT requests. Cutoff events go to the access log as lines with an
``event`` field (``cutoff_default``, ``cutoff_set``, ``cutoff_request_refused``,
``cutoff_reached``).

This file is copied verbatim into the proxy Pod, so it must not import
anything outside the standard library.
"""
import argparse
import datetime
import ipaddress
import json
import math
import os
import re
import select
import socket
import socketserver
import sys
import threading
import time

HOST_PATTERN = re.compile(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+')
MAX_HEADER = 16384
MAX_HELLO = 65536
HEADER_TIMEOUT = 30.0
HELLO_TIMEOUT = 30.0
CONNECT_TIMEOUT = 20.0
DEFAULT_IDLE_TIMEOUT = 1800.0
DEFAULT_MAX_CONNECTIONS = 64
CUTOFF_POLL = 0.5          # seconds between looks at the cutoff request file
RELAY_TICK = 1.0           # open tunnels re-check the cutoff at least this often
CUTOFF_REASON = 'session cutoff passed'
_EXTRA_BLOCKED = tuple(ipaddress.ip_network(n) for n in (
    '192.0.0.0/24', '192.88.99.0/24', '64:ff9b::/96', '64:ff9b:1::/48'))


class Denied(Exception):
    """A refusal with a short, loggable reason and an HTTP status."""

    def __init__(self, reason, status=403):
        super().__init__(reason)
        self.reason = reason
        self.status = status


def valid_allow_entry(host):
    return type(host) is str and len(host) <= 253 and HOST_PATTERN.fullmatch(host) is not None


def normalise_allowlist(hosts):
    if isinstance(hosts, (str, bytes)):
        raise ValueError('allowlist must be a list of host names')
    hosts = list(hosts)
    if not hosts or any(not valid_allow_entry(h) for h in hosts):
        raise ValueError('exact lower-case host names required')
    for h in hosts:
        try:
            ipaddress.ip_address(h)
        except ValueError:
            continue
        raise ValueError('IP literals cannot be allowlisted')
    return frozenset(hosts)


def parse_request_head(head):
    """Return (host, port) for a CONNECT request head; raise Denied otherwise."""
    try:
        text = head.decode('ascii')
    except UnicodeDecodeError:
        raise Denied('non-ascii request', 400)
    line = text.split('\r\n', 1)[0]
    parts = line.split(' ')
    if len(parts) != 3 or parts[2] not in ('HTTP/1.0', 'HTTP/1.1'):
        raise Denied('malformed request line', 400)
    method, target = parts[0], parts[1]
    if method != 'CONNECT':
        raise Denied('method not allowed: ' + method[:16], 405)
    if target.startswith('['):
        raise Denied('ip literal')
    host, sep, port_text = target.rpartition(':')
    if not sep or not host or not port_text.isdigit() or len(port_text) > 5:
        raise Denied('malformed CONNECT target', 400)
    return host, int(port_text)


def check_target(host, port, allowed):
    """Return the normalised host if (host, port) may be tunnelled; raise Denied."""
    if any(c in host for c in '%/@\\\x00 '):
        raise Denied('malformed host', 400)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise Denied('ip literal')
    if port != 443:
        raise Denied('port not allowed')
    if host not in allowed:
        raise Denied('host not allowed')
    return host


def public_address(address):
    ip = ipaddress.ip_address(address)
    if (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified
            or any(ip in net for net in _EXTRA_BLOCKED if net.version == ip.version)):
        return False
    if ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local):
        return False
    return True


def resolve_public(host, port, resolver=socket.getaddrinfo):
    """Resolve once; every answer must be public. Return [(family, sockaddr)]."""
    try:
        records = resolver(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise Denied('resolution failed', 502)
    if not records:
        raise Denied('resolution failed', 502)
    out = []
    for family, _kind, _proto, _canon, sockaddr in records:
        if not public_address(sockaddr[0]):
            raise Denied('non-public address')
        out.append((family, sockaddr))
    return out


def client_hello_sni(data):
    """SNI of a TLS ClientHello; None while incomplete; Denied when not acceptable."""
    if len(data) > MAX_HELLO:
        raise Denied('oversized TLS hello')
    handshake = bytearray()
    offset = 0
    while len(data) - offset >= 5:
        kind, major = data[offset], data[offset + 1]
        length = int.from_bytes(data[offset + 3:offset + 5], 'big')
        if kind != 22 or major != 3 or length > 18432:
            raise Denied('TLS ClientHello required')
        if len(data) - offset < 5 + length:
            return None
        handshake.extend(data[offset + 5:offset + 5 + length])
        offset += 5 + length
        if len(handshake) < 4:
            continue
        if handshake[0] != 1:
            raise Denied('TLS ClientHello required')
        size = int.from_bytes(handshake[1:4], 'big')
        if size > MAX_HELLO:
            raise Denied('oversized TLS hello')
        if len(handshake) < 4 + size:
            continue
        hello = bytes(handshake[4:4 + size])
        pos = 34  # legacy_version (2) + random (32)

        def take(n):
            nonlocal pos
            if pos + n > len(hello):
                raise Denied('truncated TLS hello')
            chunk = hello[pos:pos + n]
            pos += n
            return chunk

        take(take(1)[0])                              # session id
        take(int.from_bytes(take(2), 'big'))          # cipher suites
        take(take(1)[0])                              # compression methods
        extensions = take(int.from_bytes(take(2), 'big'))
        if pos != len(hello):
            raise Denied('trailing TLS hello data')
        position, names, seen = 0, [], set()
        while position < len(extensions):
            if position + 4 > len(extensions):
                raise Denied('invalid TLS extension')
            tag = int.from_bytes(extensions[position:position + 2], 'big')
            n = int.from_bytes(extensions[position + 2:position + 4], 'big')
            position += 4
            if tag in seen or position + n > len(extensions):
                raise Denied('invalid TLS extension')
            seen.add(tag)
            value = extensions[position:position + n]
            position += n
            if tag == 0xfe0d:
                raise Denied('encrypted ClientHello unsupported')
            if tag == 0:
                if len(value) < 2 or int.from_bytes(value[:2], 'big') != len(value) - 2:
                    raise Denied('invalid SNI')
                p = 2
                while p < len(value):
                    if p + 3 > len(value):
                        raise Denied('invalid SNI')
                    name_type = value[p]
                    ln = int.from_bytes(value[p + 1:p + 3], 'big')
                    p += 3
                    if name_type != 0 or p + ln > len(value):
                        raise Denied('invalid SNI')
                    try:
                        names.append(value[p:p + ln].decode('ascii').lower().rstrip('.'))
                    except UnicodeDecodeError:
                        raise Denied('invalid SNI')
                    p += ln
        if len(names) != 1 or not names[0]:
            raise Denied('one SNI required')
        return names[0]
    return None


def _utc(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isoformat(timespec='milliseconds')


class ProxyServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True
    block_on_close = False
    request_queue_size = 128

    def __init__(self, address, allowed, log_path, *, max_connections=DEFAULT_MAX_CONNECTIONS,
                 idle_timeout=DEFAULT_IDLE_TIMEOUT, resolver=socket.getaddrinfo,
                 connector=None, default_cutoff_seconds=None, cutoff_request=None,
                 cutoff_ack=None, clock=time.time):
        self.allowed = normalise_allowlist(allowed)
        self.log_path = log_path
        self.log_lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(max_connections)
        self.idle_timeout = float(idle_timeout)
        self.resolver = resolver
        self.connector = connector or _connect
        self.clock = clock
        self.cutoff_lock = threading.Lock()
        self.cutoff_request = cutoff_request
        self.cutoff_ack = cutoff_ack
        self.cutoff_moved = False
        self.cutoff_reached_logged = False
        self.open_tunnels = 0
        self.started_epoch = clock()
        self.default_cutoff = None
        if default_cutoff_seconds is not None:
            secs = float(default_cutoff_seconds)
            if not math.isfinite(secs) or secs <= 0:
                raise ValueError('default cutoff must be a positive number of seconds')
            self.default_cutoff = self.started_epoch + secs
        self.cutoff = self.default_cutoff
        super().__init__(address, Handler)
        if self.default_cutoff is not None:
            self.record({'time': _utc(self.started_epoch), 'event': 'cutoff_default',
                         'cutoff_epoch': round(self.default_cutoff, 3), 'cutoff': _utc(self.default_cutoff),
                         'after_seconds': secs})

    def record(self, event):
        line = json.dumps(event, sort_keys=True) + '\n'
        with self.log_lock, open(self.log_path, 'a', encoding='utf-8') as out:
            out.write(line)

    # ------------------------------------------------------------------ cutoff
    def cutoff_passed(self, now=None):
        cutoff = self.cutoff
        return cutoff is not None and (self.clock() if now is None else now) >= cutoff

    def set_cutoff(self, requested_epoch, source='controller'):
        """Move the cutoff once, to ``min(requested, default)``. Returns the acknowledgement."""
        now = self.clock()
        with self.cutoff_lock:
            ack = {'time': _utc(now), 'proxy_epoch': round(now, 3), 'source': source,
                   'default_epoch': None if self.default_cutoff is None else round(self.default_cutoff, 3)}
            try:
                requested = float(requested_epoch)
            except (TypeError, ValueError):
                requested = float('nan')
            if self.cutoff_moved:
                ack.update(event='cutoff_request_refused', reason='cutoff already moved',
                           cutoff_epoch=round(self.cutoff, 3))
            elif not math.isfinite(requested):
                ack.update(event='cutoff_request_refused', reason='invalid cutoff')
            else:
                applied = requested if self.default_cutoff is None else min(requested, self.default_cutoff)
                self.cutoff, self.cutoff_moved = applied, True
                ack.update(event='cutoff_set', requested_epoch=round(requested, 3),
                           cutoff_epoch=round(applied, 3), cutoff=_utc(applied),
                           clamped_to_default=applied < requested, seconds_left=round(applied - now, 3))
        self.record(ack)
        return ack

    def poll_cutoff_request(self):
        """Apply the controller's request file once (if present and not yet handled)."""
        if not self.cutoff_request or self.cutoff_moved:
            return None
        try:
            with open(self.cutoff_request, 'rb') as fh:
                raw = fh.read(4096)
        except FileNotFoundError:
            return None
        except OSError as exc:
            return self._ack(self.set_cutoff(None, 'request unreadable: ' + type(exc).__name__))
        try:
            req = json.loads(raw.decode('ascii'))
            requested = float(req['written_epoch']) + float(req['remaining_s'])
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            requested = None
        return self._ack(self.set_cutoff(requested, 'request file'))

    def _ack(self, ack):
        if self.cutoff_ack:
            tmp = self.cutoff_ack + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as out:
                out.write(json.dumps(ack, sort_keys=True))
            os.replace(tmp, self.cutoff_ack)
        return ack

    def check_cutoff_reached(self):
        """Log ``cutoff_reached`` once when the cutoff has passed."""
        if self.cutoff_reached_logged or not self.cutoff_passed():
            return False
        self.cutoff_reached_logged = True
        self.record({'time': _utc(self.clock()), 'event': 'cutoff_reached',
                     'cutoff_epoch': round(self.cutoff, 3), 'cutoff': _utc(self.cutoff),
                     'open_tunnels': self.open_tunnels, 'moved_by_controller': self.cutoff_moved})
        return True

    def watch_cutoff(self, stop=None, interval=CUTOFF_POLL):
        while stop is None or not stop.is_set():
            try:
                self.poll_cutoff_request()
                self.check_cutoff_reached()
            except Exception as exc:  # noqa: BLE001 - keep watching; the cutoff itself still holds
                self.record({'time': _utc(self.clock()), 'event': 'cutoff_watch_error',
                             'error': type(exc).__name__})
            time.sleep(interval)


def _connect(addresses):
    last = None
    for family, sockaddr in addresses:
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(CONNECT_TIMEOUT)
        try:
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last = exc
            sock.close()
    raise Denied('connect failed: ' + type(last).__name__ if last else 'connect failed', 502)


def _send_status(sock, status, reason):
    text = {200: 'Connection Established', 400: 'Bad Request', 403: 'Forbidden',
            405: 'Method Not Allowed', 502: 'Bad Gateway', 503: 'Service Unavailable'}.get(status, 'Error')
    try:
        if status == 200:
            sock.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
        else:
            sock.sendall(('HTTP/1.1 %d %s\r\nContent-Length: 0\r\nConnection: close\r\n'
                          'X-CaesrBench-Proxy: %s\r\n\r\n' % (status, text, reason)).encode('ascii', 'replace'))
    except OSError:
        pass


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        server = self.server
        start = time.time()
        event = {'time': _utc(start), 'client': self.client_address[0], 'host': None, 'port': None,
                 'decision': 'deny', 'reason': None, 'bytes_up': 0, 'bytes_down': 0}
        remote = None
        if not server.slots.acquire(blocking=False):
            event['reason'] = 'too many connections'
            _send_status(self.request, 503, event['reason'])
            event['duration_s'] = round(time.time() - start, 3)
            server.record(event)
            return
        try:
            sock = self.request
            sock.settimeout(HEADER_TIMEOUT)
            data = b''
            while b'\r\n\r\n' not in data:
                chunk = sock.recv(4096)
                if not chunk:
                    raise Denied('incomplete request', 400)
                data += chunk
                if len(data) > MAX_HEADER:
                    raise Denied('oversized request head', 400)
            head, rest = data.split(b'\r\n\r\n', 1)
            host, port = parse_request_head(head)
            host = host.lower().rstrip('.') if host.isascii() else host
            event['host'], event['port'] = host[:253], port
            if server.cutoff_passed():
                raise Denied(CUTOFF_REASON)
            host = check_target(host, port, server.allowed)
            addresses = resolve_public(host, port, server.resolver)
            if server.cutoff_passed():
                raise Denied(CUTOFF_REASON)
            remote = server.connector(addresses)
            if server.cutoff_passed():
                raise Denied(CUTOFF_REASON)
            event['remote_ip'] = remote.getpeername()[0]
            _send_status(sock, 200, '')
            sock.settimeout(HELLO_TIMEOUT)
            hello = rest
            while (sni := client_hello_sni(hello)) is None:
                chunk = sock.recv(16384)
                if not chunk:
                    raise Denied('incomplete TLS hello')
                hello += chunk
            if sni != host:
                raise Denied('SNI mismatch')
            if server.cutoff_passed():
                raise Denied(CUTOFF_REASON)
            event['decision'], event['reason'] = 'allow', 'allowlisted'
            remote.sendall(hello)
            event['bytes_up'] = len(hello)
            with server.cutoff_lock:
                server.open_tunnels += 1
            try:
                self._relay(sock, remote, event)
            finally:
                with server.cutoff_lock:
                    server.open_tunnels -= 1
        except Denied as exc:
            event['decision'], event['reason'] = 'deny', exc.reason
            if event.get('remote_ip') is None:
                _send_status(self.request, exc.status, exc.reason)
        except (OSError, ValueError) as exc:
            if event['decision'] == 'allow':
                event['reason'] = 'allowlisted; ended ' + type(exc).__name__
            else:
                event['reason'] = 'error ' + type(exc).__name__
        finally:
            if remote is not None:
                remote.close()
            event['duration_s'] = round(time.time() - start, 3)
            try:
                server.record(event)
            finally:
                server.slots.release()

    def _relay(self, sock, remote, event):
        sock.settimeout(None)
        remote.settimeout(None)
        peers = {sock: (remote, 'bytes_up'), remote: (sock, 'bytes_down')}
        server = self.server
        last = time.monotonic()
        while True:
            if server.cutoff_passed():
                event['reason'] = 'allowlisted; closed at cutoff'
                return
            idle_left = server.idle_timeout - (time.monotonic() - last)
            if idle_left <= 0:
                event['reason'] = 'allowlisted; idle timeout'
                return
            ready, _, _ = select.select(list(peers), [], [], min(idle_left, RELAY_TICK))
            if not ready:
                continue
            last = time.monotonic()
            for source in ready:
                chunk = source.recv(65536)
                if not chunk:
                    return
                target, key = peers[source]
                target.sendall(chunk)
                event[key] += len(chunk)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    parser.add_argument('--listen', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=3128)
    parser.add_argument('--allow', action='append', required=True, help='exact lower-case host; repeatable')
    parser.add_argument('--log', required=True)
    parser.add_argument('--max-connections', type=int, default=DEFAULT_MAX_CONNECTIONS)
    parser.add_argument('--idle-timeout', type=float, default=DEFAULT_IDLE_TIMEOUT)
    parser.add_argument('--default-cutoff-seconds', type=float, default=None,
                        help='refuse everything this long after start unless the controller moves it earlier')
    parser.add_argument('--cutoff-request', default=None, help='controller request file (private volume)')
    parser.add_argument('--cutoff-ack', default=None, help='acknowledgement file for the controller')
    args = parser.parse_args(argv)
    server = ProxyServer((args.listen, args.port), args.allow, args.log,
                         max_connections=args.max_connections, idle_timeout=args.idle_timeout,
                         default_cutoff_seconds=args.default_cutoff_seconds,
                         cutoff_request=args.cutoff_request, cutoff_ack=args.cutoff_ack)
    print(json.dumps({'listening': [args.listen, args.port], 'allow': sorted(server.allowed),
                      'default_cutoff_epoch': server.default_cutoff}), flush=True)
    if server.default_cutoff is not None or server.cutoff_request:
        threading.Thread(target=server.watch_cutoff, name='cutoff', daemon=True).start()
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
