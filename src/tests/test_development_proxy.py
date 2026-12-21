"""Offline policy tests plus local-only proxy protocol fixtures (no internet)."""
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from caesrbench.runtime.development_proxy import destination,Proxy


def address(ip,port=443):
    return [(socket.AF_INET6 if ':' in ip else socket.AF_INET,socket.SOCK_STREAM,6,'',(ip,port))]


class DestinationTests(unittest.TestCase):
    def test_reject_private_reserved_and_transition_destinations(self):
        for ip in ('127.0.0.1','172.20.1.3','169.254.169.254','172.16.0.1','192.168.1.1',
                   '100.100.100.200','0.0.0.0','224.0.0.1','198.18.0.1','::1','fc00::1',
                   'fe80::1','fec0::1','192.0.0.8','192.88.99.1','::ffff:8.8.8.8','2002:0808:0808::1','64:ff9b::a00:1'):
            with self.subTest(ip=ip),self.assertRaises(ValueError):
                destination('example.org',443,resolver=lambda *a,**kw:address(ip))

    def test_mixed_dns_answers_fail_closed(self):
        with self.assertRaises(ValueError):
            destination('example.org',443,resolver=lambda *a,**kw:address('8.8.8.8')+address('172.20.1.3'))

    def test_numeric_checked_addresses_are_returned_for_pinned_connect(self):
        def resolver(*a,**kw):return address('8.8.8.8')
        host,records=destination('EXAMPLE.ORG.',443,resolver=resolver)
        self.assertEqual(host,'example.org')
        self.assertEqual(records[0][-1],('8.8.8.8',443))

    def test_ports_private_names_and_blocklist(self):
        for host,port in [('localhost',80),('x.local',80),('kubernetes.default.svc',443),
                          ('api.private.example',443),('a.api.private.example',443),
                          ('example.org',22),('example.org',8080),('x%25.example',443),
                          ('user@example.org',443)]:
            with self.subTest(host=host,port=port),self.assertRaises(ValueError):
                destination(host,port,('api.private.example',),resolver=lambda *a,**kw:address('8.8.8.8'))


class ProxyProtocolTests(unittest.TestCase):
    def transact(self,request,**kwargs):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);server=Proxy(root/'proxy.sock',root/'audit.jsonl',**kwargs)
            try:
                with socket.socket(socket.AF_UNIX) as client:
                    client.settimeout(2);client.connect(str(root/'proxy.sock'))
                    client.sendall(request)
                    result=b''
                    while chunk:=client.recv(65536):result+=chunk
            finally:self.assertTrue(server.close())
            return result,[json.loads(line) for line in (root/'audit.jsonl').read_text().splitlines()]

    def test_private_requests_denied_and_secrets_not_logged(self):
        result,audit=self.transact(b'GET http://127.0.0.1/private?token=secret-token HTTP/1.1\r\n'
                                  b'Authorization: Bearer private-credential\r\n\r\n')
        self.assertIn(b'403 Forbidden',result)
        self.assertEqual(audit[0]['status'],'denied')
        self.assertNotIn('secret-token',json.dumps(audit))
        self.assertNotIn('private-credential',json.dumps(audit))

    def test_connect_and_url_credentials_cannot_bypass_policy(self):
        for request in (b'CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n',
                        b'CONNECT example.org:22 HTTP/1.1\r\n\r\n',
                        b'GET http://user:secret@example.org/ HTTP/1.1\r\n\r\n',
                        b'GET /relative HTTP/1.1\r\n\r\n'):
            with self.subTest(request=request):
                result,audit=self.transact(request)
                self.assertIn(b'403 Forbidden',result)
                self.assertEqual(audit[0]['status'],'denied')

    def test_dns_failure_has_no_unvalidated_fallback(self):
        with patch('caesrbench.runtime.development_proxy.destination',side_effect=socket.gaierror('unavailable')):
            result,audit=self.transact(b'CONNECT example.org:443 HTTP/1.1\r\n\r\n')
        self.assertIn(b'403 Forbidden',result)
        self.assertEqual(audit[0]['status'],'denied')

    def test_plain_http_pins_destination_strips_proxy_credentials_and_does_not_follow_redirect(self):
        observed=[]
        with socket.socket() as upstream:
            upstream.bind(('127.0.0.1',0));upstream.listen(1)
            port=upstream.getsockname()[1]
            def serve():
                with upstream.accept()[0] as conn:
                    conn.settimeout(2);request=b''
                    while b'\r\n\r\n' not in request:request+=conn.recv(4096)
                    observed.append(request)
                    conn.sendall(b'HTTP/1.1 302 Found\r\nLocation: http://169.254.169.254/\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            worker=threading.Thread(target=serve);worker.start()
            with patch('caesrbench.runtime.development_proxy.destination',return_value=('example.org',address('127.0.0.1',port))):
                result,audit=self.transact(b'GET http://example.org/ HTTP/1.1\r\nHost: malicious.invalid\r\n'
                    b'Proxy-Authorization: Basic secret\r\n\r\n')
            worker.join(timeout=2)
        self.assertIn(b'302 Found',result)
        self.assertIn(b'Host: example.org',observed[0])
        self.assertNotIn(b'malicious.invalid',observed[0])
        self.assertNotIn(b'secret',observed[0])
        self.assertEqual(audit[0]['status'],'allowed')
        denied,_=self.transact(b'GET http://169.254.169.254/ HTTP/1.1\r\n\r\n')
        self.assertIn(b'403 Forbidden',denied)

    def test_audit_write_failure_fails_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);server=Proxy(root/'proxy.sock',root/'missing/audit.jsonl')
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(str(root/'proxy.sock'))
                client.sendall(b'CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n')
                self.assertIn(b'403',client.recv(4096))
            self.assertFalse(server.close())
