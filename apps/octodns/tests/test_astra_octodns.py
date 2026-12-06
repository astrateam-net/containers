import socket
import ssl
import struct
import sys
import threading
import types

import dns.message
import dns.rdataclass
import dns.zone
import dns.name
import dns.rcode
import dns.rdatatype
import dns.rrset
import dns.tsig
import dns.tsigkeyring
import pytest
import trustme
from octodns.record import Record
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


OWNER = 'octodns:technitium'

# What AD holds: one record of ours, one of another writer, AD's own DC record
# with no marker, and our marker left without its record.
AD_ZONE = """
$ORIGIN example.com.
@            300 IN SOA ns.example.com. hostmaster.example.com. 1 3600 600 86400 300
@            300 IN NS  dc01.example.com.
app          300 IN A   10.0.0.1
ddo-a.app    300 IN TXT "owned-by=octodns:technitium"
legacy       300 IN A   10.0.0.2
ddo-a.legacy 300 IN TXT "owned-by=ddo-ops:ivn-swarm"
dc01         300 IN A   10.0.0.3
ddo-a.gone   300 IN TXT "owned-by=octodns:technitium"
old          300 IN A   10.0.0.4
ddo-a.old    300 IN TXT "owned-by=octodns:technitium"
"""


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(AdProvider, '_host', lambda self, host, ipv6: host)
    p = AdProvider('ad', hosts=['dc01.example.com', 'dc02.example.com'], owner=OWNER)
    monkeypatch.setattr(
        p,
        '_transfer',
        lambda name: dns.zone.from_text(AD_ZONE, origin=name, relativize=False),
    )
    return p


def _desired(records):
    zone = Zone(ZONE, [])
    for name, _type, value in records:
        zone.add_record(
            Record.new(zone, name, {'type': _type, 'ttl': 300, 'value': value})
        )
    return zone


def test_ad_provider_refuses_bad_config(monkeypatch):
    monkeypatch.setattr(AdProvider, '_host', lambda self, host, ipv6: host)
    with pytest.raises(ValueError, match='FQDN'):
        AdProvider('ad', hosts=['10.1.0.10'], owner=OWNER)
    with pytest.raises(ValueError, match='GSS-TSIG'):
        AdProvider('ad', hosts=['dc01.example.com'], owner=OWNER, key_name=KEY_NAME)
    with pytest.raises(ValueError, match='owner'):
        AdProvider('ad', hosts=['dc01.example.com'], owner='')


def test_ad_provider_sees_only_its_own(provider):
    zone = Zone(ZONE, [])
    provider.populate(zone, target=True)
    assert {(r.name, r._type) for r in zone.records} == {('app', 'A'), ('old', 'A')}
    assert provider._foreign[ZONE] == {('legacy', 'A'), ('dc01', 'A')}
    assert provider._orphans[ZONE] == {('gone', 'A')}


def test_ad_provider_plans_only_its_own(provider):
    desired = _desired(
        [
            ('app', 'A', '10.0.0.9'),  # ours, changed
            ('legacy', 'A', '10.0.0.2'),  # another writer's: left alone
            ('dc01', 'CNAME', 'x.example.com.'),  # collides with AD's record
            ('*.wild', 'A', '10.0.0.5'),  # AD refuses wildcards
            ('fresh', 'A', '10.0.0.6'),
            ('gone', 'A', '10.0.0.7'),
        ]
    )
    plan = provider.plan(desired)
    got = {(c.__class__.__name__, c.record.name) for c in plan.changes}
    assert got == {
        ('Update', 'app'),
        ('Create', 'fresh'),
        ('Create', 'gone'),
        ('Delete', 'old'),
    }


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


class _FakeDC:
    '''Answers TKEY with an AP-REP, records UPDATEs, refuses what it is told to.'''

    def __init__(self, down=(), refuse=()):
        self.down = set(down)
        self.refuse = set(refuse)
        self.updates = []

    def __call__(self, message, host, port, timeout):
        if host in self.down:
            raise OSError(f'{host} unreachable')
        response = dns.message.make_response(message)
        if message.question[0].rdtype == dns.rdatatype.TKEY:
            tkey = message.additional[0]
            answer = dns.rrset.RRset(tkey.name, tkey.rdclass, tkey.rdtype)
            answer.add(tkey[0].replace(key=b'ap-rep'))
            response.answer.append(answer)
            return response
        self.updates.append((host, message))
        names = {rrset.name.to_text() for rrset in message.update}
        if names & self.refuse:
            response.set_rcode(dns.rcode.YXRRSET)
        return response


def _wire(rrset):
    # dnspython keeps the record class and marks NONE/ANY in `deleting`
    rdclass = rrset.deleting if rrset.deleting is not None else rrset.rdclass
    return (
        rrset.name.to_text(),
        dns.rdataclass.to_text(rdclass),
        dns.rdatatype.to_text(rrset.rdtype),
    )


def _sections(update):
    return (
        sorted(_wire(r) for r in update.prerequisite),
        sorted(_wire(r) for r in update.update),
    )


def test_ad_provider_guards_every_change(provider, fake_gssapi, monkeypatch):
    dc = _FakeDC()
    monkeypatch.setattr('dns.query.tcp', dc)
    plan = provider.plan(
        _desired([('app', 'A', '10.0.0.9'), ('fresh', 'A', '10.0.0.6'), ('gone', 'A', '10.0.0.7')])
    )
    provider.apply(plan)

    assert fake_gssapi[0].name == 'DNS@dc01.example.com'
    # the TKEY key name is one bare label, never under the DC's name
    tkey_names = {m.keyname for _, m in dc.updates}
    assert all(len(name.labels) == 2 for name in tkey_names)  # label + root
    sent = {}
    for _, message in dc.updates:
        prereq, changes = _sections(message)
        data = next(n for n, _, _ in changes if not n.startswith('ddo-'))
        sent[data] = (prereq, changes)
    # create: name and marker must be absent; both are added
    assert sent['fresh.example.com.'] == (
        [('ddo-a.fresh.example.com.', 'NONE', 'TXT'), ('fresh.example.com.', 'NONE', 'A')],
        [('ddo-a.fresh.example.com.', 'IN', 'TXT'), ('fresh.example.com.', 'IN', 'A')],
    )
    # update: our marker must be there with our value
    assert sent['app.example.com.'] == (
        [('ddo-a.app.example.com.', 'IN', 'TXT')],
        [('app.example.com.', 'ANY', 'A'), ('app.example.com.', 'IN', 'A')],
    )
    # orphaned marker: reuse it instead of requiring it absent
    assert sent['gone.example.com.'] == (
        [('ddo-a.gone.example.com.', 'IN', 'TXT'), ('gone.example.com.', 'NONE', 'A')],
        [('gone.example.com.', 'IN', 'A')],
    )
    # delete: our marker must be there; record and marker both go
    assert sent['old.example.com.'] == (
        [('ddo-a.old.example.com.', 'IN', 'TXT')],
        [('ddo-a.old.example.com.', 'ANY', 'TXT'), ('old.example.com.', 'ANY', 'A')],
    )
    for _, message in dc.updates:
        assert message.keyalgorithm == dns.tsig.GSS_TSIG


def test_ad_provider_fails_over_to_next_dc(provider, fake_gssapi, monkeypatch):
    dc = _FakeDC(down={'dc01.example.com'})
    monkeypatch.setattr('dns.query.tcp', dc)
    provider.apply(provider.plan(_desired([('fresh', 'A', '10.0.0.6')])))
    # fresh is created; app and old, ours and not desired, are deleted
    assert [host for host, _ in dc.updates] == ['dc02.example.com'] * 3
    assert fake_gssapi[-1].name == 'DNS@dc02.example.com'
    assert provider._server == 'dc02.example.com'


def test_ad_provider_one_refusal_does_not_block_the_rest(
    provider, fake_gssapi, monkeypatch
):
    dc = _FakeDC(refuse={'fresh.example.com.'})
    monkeypatch.setattr('dns.query.tcp', dc)
    plan = provider.plan(_desired([('app', 'A', '10.0.0.9'), ('fresh', 'A', '10.0.0.6')]))
    with pytest.raises(Rfc2136ProviderUpdateFailed, match='fresh.example.com. YXRRSET'):
        provider.apply(plan)
    assert len(dc.updates) == 3  # app, fresh, old
