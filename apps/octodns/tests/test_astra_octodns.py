import socket
import ssl
import struct
import sys
import threading
import types

import dns.message
import dns.name
import dns.rcode
import dns.rdatatype
import dns.rrset
import dns.tsig
import dns.tsigkeyring
import pytest
import trustme
from octodns.record import Create, Record
from octodns.zone import Zone
from octodns_bind import AxfrSourceZoneTransferFailed, Rfc2136ProviderUpdateFailed

from astra_octodns import AdProvider, TlsAxfrSource

KEY_NAME = 'octodns.'
SECRET = 'c2VjcmV0c2VjcmV0c2VjcmV0'
ZONE = 'example.com.'


def _recv(conn, n):
    data = b''
    while len(data) < n:
        chunk = conn.recv(n - len(data))
        if not chunk:
            raise EOFError
        data += chunk
    return data


@pytest.fixture
def dot_server():
    '''
    One-shot DoT server whose certificate names only "localhost". It answers
    an AXFR for example.com. in one envelope, signed with the query's key, and
    reports the negotiated ALPN and SNI.
    '''
    ca = trustme.CA()
    cert = ca.issue_cert('localhost')
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    cert.configure_cert(ctx)
    ctx.set_alpn_protocols(['dot'])
    seen = {}

    def sni(sock, name, _):
        seen['sni'] = name

    ctx.sni_callback = sni
    listener = socket.create_server(('127.0.0.1', 0))
    port = listener.getsockname()[1]
    keyring = dns.tsigkeyring.from_text({KEY_NAME: SECRET})

    def serve():
        try:
            raw, _ = listener.accept()
            with ctx.wrap_socket(raw, server_side=True) as conn:
                seen['alpn'] = conn.selected_alpn_protocol()
                (length,) = struct.unpack('!H', _recv(conn, 2))
                try:
                    query = dns.message.from_wire(
                        _recv(conn, length), keyring=keyring
                    )
                except dns.tsig.BadSignature:
                    return
                response = dns.message.make_response(query)
                soa = dns.rrset.from_text(
                    ZONE,
                    300,
                    'IN',
                    'SOA',
                    'ns.example.com. hostmaster.example.com. 1 3600 600 86400 300',
                )
                a = dns.rrset.from_text(
                    'app.example.com.', 300, 'IN', 'A', '10.0.0.6'
                )
                response.answer = [soa, a, soa]
                wire = response.to_wire()
                conn.sendall(struct.pack('!H', len(wire)) + wire)
        except (OSError, ssl.SSLError, EOFError):
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield port, ca, seen
    listener.close()
    thread.join(timeout=5)


def _source(port, ca_file, **kwargs):
    args = dict(
        host='127.0.0.1',
        port=port,
        tls_server_name='localhost',
        tls_ca_file=ca_file,
        key_name=KEY_NAME,
        key_secret=SECRET,
        timeout=5,
    )
    args.update(kwargs)
    return TlsAxfrSource('technitium', **args)


def test_tls_axfr_reads_zone(dot_server, tmp_path):
    port, ca, seen = dot_server
    ca_file = tmp_path / 'ca.pem'
    ca.cert_pem.write_to_path(str(ca_file))
    zone = Zone(ZONE, [])
    _source(port, str(ca_file)).populate(zone)
    assert {(r.name, r._type, r.values[0]) for r in zone.records} == {
        ('app', 'A', '10.0.0.6')
    }
    assert seen == {'sni': 'localhost', 'alpn': 'dot'}


def test_tls_axfr_rejects_wrong_name(dot_server, tmp_path):
    port, ca, _ = dot_server
    ca_file = tmp_path / 'ca.pem'
    ca.cert_pem.write_to_path(str(ca_file))
    with pytest.raises(AxfrSourceZoneTransferFailed):
        _source(port, str(ca_file), tls_server_name='other.example.com').populate(
            Zone(ZONE, [])
        )


def test_tls_axfr_rejects_wrong_key(dot_server, tmp_path):
    port, ca, _ = dot_server
    ca_file = tmp_path / 'ca.pem'
    ca.cert_pem.write_to_path(str(ca_file))
    with pytest.raises(AxfrSourceZoneTransferFailed):
        _source(port, str(ca_file), key_secret='d3JvbmdzZWNyZXR3cm9uZw==').populate(
            Zone(ZONE, [])
        )


def test_tls_source_needs_a_name_for_an_address():
    with pytest.raises(ValueError, match='tls_server_name'):
        TlsAxfrSource('technitium', host='127.0.0.1')


def test_ad_provider_refuses_address_and_hmac_key():
    with pytest.raises(ValueError, match='FQDN'):
        AdProvider('ad', host='10.1.0.10')
    with pytest.raises(ValueError, match='GSS-TSIG'):
        AdProvider('ad', host='localhost', key_name=KEY_NAME, key_secret=SECRET)


def test_ad_provider_reads_unsigned():
    assert AdProvider('ad', host='localhost')._auth_params() == {}


class _FakeContext:
    '''Two-leg Kerberos: AP-REQ out, AP-REP in.'''

    def __init__(self, name, usage):
        self.name = str(name)
        self.complete = False
        self.tokens = []

    def step(self, token=None):
        self.tokens.append(token)
        if token is not None:
            self.complete = True
            return None
        return b'ap-req'

    def get_signature(self, data):
        return b'mic'

    def verify_signature(self, data, mic):
        pass


@pytest.fixture
def fake_gssapi(monkeypatch):
    contexts = []

    def context(name, usage):
        ctx = _FakeContext(name, usage)
        contexts.append(ctx)
        return ctx

    module = types.SimpleNamespace(
        SecurityContext=context,
        Name=lambda value, kind: value,
        NameType=types.SimpleNamespace(hostbased_service='hostbased'),
    )
    monkeypatch.setitem(sys.modules, 'gssapi', module)
    return contexts


def _kerberos_reply(message):
    response = dns.message.make_response(message)
    if message.question[0].rdtype == dns.rdatatype.TKEY:
        tkey = message.additional[0]
        answer = dns.rrset.RRset(tkey.name, tkey.rdclass, tkey.rdtype)
        answer.add(tkey[0].replace(key=b'ap-rep'))
        response.answer.append(answer)
    return response


def _plan(provider):
    desired = Zone(ZONE, [])
    record = Record.new(
        desired, 'app', {'type': 'A', 'ttl': 300, 'value': '10.0.0.6'}
    )
    desired.add_record(record)
    return types.SimpleNamespace(desired=desired, changes=[Create(record)])


def test_ad_provider_negotiates_then_signs_update(fake_gssapi, monkeypatch):
    sent = []

    def tcp(message, host, port, timeout):
        sent.append(message)
        return _kerberos_reply(message)

    monkeypatch.setattr('dns.query.tcp', tcp)
    provider = AdProvider('ad', host='localhost')
    assert provider._apply(_plan(provider))

    ctx = fake_gssapi[0]
    assert ctx.name == 'DNS@localhost'
    assert ctx.tokens == [None, b'ap-rep']
    tkey_query, update = sent
    assert tkey_query.question[0].rdtype == dns.rdatatype.TKEY
    assert update.keyalgorithm == dns.tsig.GSS_TSIG
    assert update.keyname == tkey_query.question[0].name


def test_ad_provider_raises_on_refused_update(fake_gssapi, monkeypatch):
    def tcp(message, host, port, timeout):
        response = _kerberos_reply(message)
        if message.question[0].rdtype != dns.rdatatype.TKEY:
            response.set_rcode(dns.rcode.REFUSED)
        return response

    monkeypatch.setattr('dns.query.tcp', tcp)
    provider = AdProvider('ad', host='localhost')
    with pytest.raises(Rfc2136ProviderUpdateFailed, match='REFUSED'):
        provider._apply(_plan(provider))
