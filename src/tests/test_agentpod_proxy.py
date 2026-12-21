import json
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import unittest

from caesrbench.agentpod import proxy
from caesrbench.agentpod.proxy import Denied
from caesrbench.agentpod import proxy_pod


def client_hello(server_hostname):
    """Real ClientHello bytes from the ssl module (no network)."""
    ctx = ssl.create_default_context()
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    obj = ctx.wrap_bio(incoming, outgoing, server_hostname=server_hostname)
    try:
        obj.do_handshake()
    except ssl.SSLWantReadError:
        pass
    return outgoing.read()


def resolver_for(address):
    def resolve(host, port, type=None):
        family = socket.AF_INET6 if ':' in address else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, '', (address, port))]
    return resolve


class AllowDenyTests(unittest.TestCase):
    allowed = proxy.normalise_allowlist(['api.anthropic.com'])

    def reason(self, fn, *args):
        with self.assertRaises(Denied) as ctx:
            fn(*args)
        return ctx.exception.reason

    def test_allowlist_validation(self):
        for bad in ('api.anthropic.com', [], ['API.anthropic.com'], ['*.anthropic.com'],
                    ['1.2.3.4'], ['localhost'], ['a b.com']):
            with self.assertRaises(ValueError):
                proxy.normalise_allowlist(bad)

    def test_request_head(self):
        self.assertEqual(proxy.parse_request_head(b'CONNECT api.anthropic.com:443 HTTP/1.1\r\nHost: x'),
                         ('api.anthropic.com', 443))
        self.assertEqual(self.reason(proxy.parse_request_head, b'GET http://example.com/ HTTP/1.1'),
                         'method not allowed: GET')
        self.assertEqual(self.reason(proxy.parse_request_head, b'CONNECT [::1]:443 HTTP/1.1'), 'ip literal')
        self.assertEqual(self.reason(proxy.parse_request_head, b'CONNECT example.com HTTP/1.1'),
                         'malformed CONNECT target')
        self.assertEqual(self.reason(proxy.parse_request_head, b'CONNECT a:443 HTTP/2'),
                         'malformed request line')

    def test_targets(self):
        self.assertEqual(proxy.check_target('api.anthropic.com', 443, self.allowed), 'api.anthropic.com')
        cases = {('api.anthropic.com', 80): 'port not allowed',
                 ('api.anthropic.com', 8443): 'port not allowed',
                 ('example.com', 443): 'host not allowed',
                 ('evil.api.anthropic.com', 443): 'host not allowed',
                 ('anthropic.com', 443): 'host not allowed',
                 ('169.254.169.254', 443): 'ip literal',
                 ('1.1.1.1', 443): 'ip literal',
                 ('api.anthropic.com@x', 443): 'malformed host'}
        for (host, port), reason in cases.items():
            self.assertEqual(self.reason(proxy.check_target, host, port, self.allowed), reason, host)

    def test_resolution_must_be_public(self):
        ok = proxy.resolve_public('api.anthropic.com', 443, resolver_for('160.79.104.10'))
        self.assertEqual(ok[0][1], ('160.79.104.10', 443))
        for addr in ('172.31.255.1', '127.0.0.1', '169.254.169.254', '192.168.1.1', '100.64.0.1',
                     '::1', 'fe80::1', 'fd00::1', '::ffff:8.8.8.8', '0.0.0.0', '224.0.0.1'):
            self.assertEqual(self.reason(proxy.resolve_public, 'h.example', 443, resolver_for(addr)),
                             'non-public address', addr)

        def mixed(host, port, type=None):
            return [(socket.AF_INET, 1, 6, '', ('8.8.8.8', port)), (socket.AF_INET, 1, 6, '', ('172.16.0.1', port))]
        self.assertEqual(self.reason(proxy.resolve_public, 'h.example', 443, mixed), 'non-public address')

        def failing(host, port, type=None):
            raise socket.gaierror('no')
        self.assertEqual(self.reason(proxy.resolve_public, 'h.example', 443, failing), 'resolution failed')

    def test_sni(self):
        hello = client_hello('api.anthropic.com')
        self.assertEqual(proxy.client_hello_sni(hello), 'api.anthropic.com')
        self.assertIsNone(proxy.client_hello_sni(hello[:40]))
        self.assertIsNone(proxy.client_hello_sni(b''))
        self.assertEqual(proxy.client_hello_sni(client_hello('Example.COM')), 'example.com')
        self.assertEqual(self.reason(proxy.client_hello_sni, b'GET / HTTP/1.1\r\n\r\n'), 'TLS ClientHello required')
        no_sni = client_hello(None)
        self.assertEqual(self.reason(proxy.client_hello_sni, no_sni), 'one SNI required')


class ServerTests(unittest.TestCase):
    """End-to-end through a local proxy; the remote is a local echo server."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / 'access.log'
        self.echo = socket.create_server(('127.0.0.1', 0))
        threading.Thread(target=self._echo, daemon=True).start()
        echo_addr = self.echo.getsockname()

        def connector(addresses):
            return socket.create_connection(echo_addr, 5)
        self.server = proxy.ProxyServer(('127.0.0.1', 0), ['api.anthropic.com'], str(self.log),
                                        max_connections=4, idle_timeout=5,
                                        resolver=resolver_for('160.79.104.10'), connector=connector)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.echo.close()
        self.tmp.cleanup()

    def _echo(self):
        while True:
            try:
                conn, _ = self.echo.accept()
            except OSError:
                return
            with conn:
                while data := conn.recv(65536):
                    conn.sendall(data)

    def request(self, head, after=b''):
        sock = socket.create_connection(self.server.server_address, 5)
        sock.sendall(head)
        status = b''
        while b'\r\n\r\n' not in status:
            chunk = sock.recv(1)
            if not chunk:
                break
            status += chunk
        echoed = b''
        if status.startswith(b'HTTP/1.1 200') and after:
            sock.sendall(after)
            sock.settimeout(5)
            try:
                while len(echoed) < len(after) and (chunk := sock.recv(65536)):
                    echoed += chunk
            except OSError:
                pass
        sock.close()
        return status.split(b'\r\n', 1)[0].decode(), echoed

    def records(self, count):
        for _ in range(100):
            lines = self.log.read_text().splitlines() if self.log.exists() else []
            if len(lines) >= count:
                return [json.loads(x) for x in lines]
            threading.Event().wait(0.05)
        self.fail('missing log lines')

    def test_allowed_and_denied(self):
        hello = client_hello('api.anthropic.com')
        status, echoed = self.request(b'CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n', hello)
        self.assertEqual(status, 'HTTP/1.1 200 Connection Established')
        self.assertEqual(echoed, hello)
        self.assertTrue(self.request(b'CONNECT example.com:443 HTTP/1.1\r\n\r\n')[0].startswith('HTTP/1.1 403'))
        self.assertTrue(self.request(b'CONNECT api.anthropic.com:80 HTTP/1.1\r\n\r\n')[0].startswith('HTTP/1.1 403'))
        self.assertTrue(self.request(b'CONNECT 169.254.169.254:443 HTTP/1.1\r\n\r\n')[0].startswith('HTTP/1.1 403'))
        self.assertTrue(self.request(b'GET http://api.anthropic.com/ HTTP/1.1\r\n\r\n')[0].startswith('HTTP/1.1 405'))
        status, echoed = self.request(b'CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n', client_hello('example.com'))
        self.assertEqual(echoed, b'')  # nothing relayed after SNI mismatch
        recs = self.records(6)
        allowed = [r for r in recs if r['decision'] == 'allow']
        self.assertEqual(len(allowed), 1)
        self.assertEqual(allowed[0]['bytes_up'], len(hello))
        self.assertEqual(allowed[0]['bytes_down'], len(hello))
        reasons = sorted(r['reason'] for r in recs if r['decision'] == 'deny')
        self.assertEqual(reasons, ['SNI mismatch', 'host not allowed', 'ip literal',
                                   'method not allowed: GET', 'port not allowed'])
        for r in recs:
            self.assertEqual(set(r) - {'remote_ip'}, {'time', 'client', 'host', 'port', 'decision', 'reason',
                                                      'bytes_up', 'bytes_down', 'duration_s'})


    def test_idle_timeout_and_connection_bound(self):
        self.server.idle_timeout = 0.3
        sock = socket.create_connection(self.server.server_address, 5)
        sock.sendall(b'CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n' + client_hello('api.anthropic.com'))
        rec = self.records(1)[0]
        self.assertEqual(rec['reason'], 'allowlisted; idle timeout')
        sock.close()
        held = [socket.create_connection(self.server.server_address, 5) for _ in range(4)]
        threading.Event().wait(0.2)
        self.assertTrue(self.request(b'CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n')[0].startswith('HTTP/1.1 503'))
        for s in held:
            s.close()


class PodSpecTests(unittest.TestCase):
    def test_spec_is_safe(self):
        pod = proxy_pod.build_proxy_pod('s1b', ['api.anthropic.com'])
        self.assertEqual(proxy_pod.check_proxy_pod(pod), [])
        spec = pod['spec']
        self.assertTrue(spec['priorityClassName'])        # the queue's priority class (site configuration)
        self.assertEqual(spec['preemptionPolicy'], 'Never')
        self.assertEqual(pod['metadata']['labels']['kueue.x-k8s.io/queue-name'], 'training')
        self.assertEqual(pod['metadata']['name'], 'wb-ap-s1b-proxy')
        command = spec['containers'][0]['command']
        self.assertIn('--allow', command)
        self.assertEqual(command[command.index('--allow') + 1], 'api.anthropic.com')
        bad = json.loads(json.dumps(pod))
        bad['spec']['automountServiceAccountToken'] = True
        bad['spec']['containers'][0]['securityContext']['capabilities'] = {'add': ['NET_ADMIN']}
        self.assertEqual(proxy_pod.check_proxy_pod(bad), ['service-account token', 'capabilities proxy'])
        with self.assertRaises(ValueError):
            proxy_pod.build_proxy_pod('s1b', ['172.16.0.1'])
        with self.assertRaises(ValueError):
            proxy_pod.build_proxy_pod('s1b', ['api.anthropic.com'], port=80)

    def test_source_is_standard_library_only(self):
        import ast
        tree = ast.parse(proxy_pod.proxy_source())
        names = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertFalse(names - set(__import__('sys').stdlib_module_names))


if __name__ == '__main__':
    unittest.main()
