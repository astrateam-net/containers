'''
octoDNS classes for an RFC 2136 setup that octodns-bind does not cover.

TlsAxfrSource reads a zone over XFR-over-TLS (RFC 9103), as Technitium serves
it on 853. AdProvider writes to Active Directory DNS with GSS-TSIG (RFC 3645),
which a zone set to "Secure only" demands.
'''

import socket
import struct
import time
import uuid

import dns.inet
import dns.message
import dns.name
import dns.query
import dns.rcode
import dns.rdataclass
import dns.rdatatype
import dns.rdtypes.ANY.TKEY
import dns.tsig
import dns.tsigkeyring
import dns.xfr
import dns.zone
from dns.exception import DNSException
from dns.update import Update as DnsUpdate
from octodns.record import Create, Rr, Update
from octodns_bind import (
    AxfrSource,
    AxfrSourceZoneTransferFailed,
    Rfc2136Provider,
    Rfc2136ProviderUpdateFailed,
)

def _is_address(host):
    try:
        dns.inet.af_for_address(host)
    except ValueError:
        return False
    return True


def _recv_exact(sock, count):
    data = b''
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise EOFError('connection closed during zone transfer')
        data += chunk
    return data


def tls_axfr(
    host, port, server_name, zone_name, timeout, keyring=None, verify=True
):
    '''
    AXFR over TLS. dnspython's own xfr opens only plain TCP; this is the same
    exchange on a TLS socket, verifying TSIG across every envelope.
    '''
    origin = dns.name.from_text(zone_name)
    query = dns.message.make_query(origin, dns.rdatatype.AXFR)
    if keyring:
        query.use_tsig(keyring)
    zone = dns.zone.Zone(origin, relativize=False)
    ctx = dns.query.make_ssl_context(verify, True, ['dot'])
    expiration = time.time() + timeout
    with dns.query.make_ssl_socket(
        dns.inet.af_for_address(host),
        socket.SOCK_STREAM,
        ctx,
        server_hostname=server_name,
    ) as sock:
        sock.settimeout(timeout)
        sock.connect((host, port))
        sock.do_handshake()
        dns.query.send_tcp(sock, query, expiration)
        with dns.xfr.Inbound(zone, dns.rdatatype.AXFR) as inbound:
            done, first, tsig_ctx = False, True, None
            while not done:
                (length,) = struct.unpack('!H', _recv_exact(sock, 2))
                response = dns.message.from_wire(
                    _recv_exact(sock, length),
                    keyring=query.keyring,
                    request_mac=query.mac,
                    xfr=True,
                    origin=zone.from_wire_origin(),
                    tsig_ctx=tsig_ctx,
                    multi=True,
                )
                if not query.is_response(
                    response, xfr_continuation=not first
                ):
                    raise dns.query.BadResponse
                first = False
                done = inbound.process_message(response)
                tsig_ctx = response.tsig_ctx
    return zone


class TlsAxfrSource(AxfrSource):
    '''
    AxfrSource over TLS on 853.

    host may be an address and tls_server_name the name its certificate
    carries, the way Technitium addresses a peer as ``name (IP)``.
    '''

    def __init__(
        self,
        id,
        host,
        *args,
        port=853,
        tls_server_name=None,
        tls_ca_file=None,
        tls_verify=True,
        **kwargs,
    ):
        server_name = tls_server_name or host
        if _is_address(server_name):
            raise ValueError(
                f'{id}: tls_server_name is required when host is an address'
            )
        super().__init__(id, host, *args, port=port, **kwargs)
        self.tls_server_name = server_name
        self.tls_verify = tls_ca_file or tls_verify

    def zone_records(self, zone, target):
        keyring = None
        if self.key_name is not None:
            keyring = dns.tsigkeyring.from_text(
                {self.key_name: (self.key_algorithm, self.key_secret)}
                if self.key_algorithm
                else {self.key_name: self.key_secret}
            )
        try:
            z = tls_axfr(
                self.host,
                self.port,
                self.tls_server_name,
                zone.name,
                self.timeout,
                keyring=keyring,
                verify=self.tls_verify,
            )
        except (DNSException, OSError, EOFError) as err:
            raise AxfrSourceZoneTransferFailed(err) from None

        records = []
        for name, ttl, rdata in z.iterate_rdatas():
            rdtype = dns.rdatatype.to_text(rdata.rdtype)
            if rdtype in self.SUPPORTS:
                records.append(Rr(name.to_text(), rdtype, ttl, rdata.to_text()))
        return records


def _tkey_query(keyname, keyring, token):
    now = int(time.time())
    tkey = dns.rdtypes.ANY.TKEY.TKEY(
        dns.rdataclass.ANY,
        dns.rdatatype.TKEY,
        dns.tsig.GSS_TSIG,
        now,
        now,
        3,  # GSS-API negotiation, RFC 2930 §2.5
        dns.rcode.NOERROR,
        token,
        b'',
    )
    query = dns.message.make_query(
        keyname, dns.rdatatype.TKEY, dns.rdataclass.ANY
    )
    query.keyring = keyring
    query.find_rrset(
        dns.message.ADDITIONAL,
        keyname,
        dns.rdataclass.ANY,
        dns.rdatatype.TKEY,
        create=True,
    ).add(tkey)
    return query


class AdProvider(Rfc2136Provider):
    '''
    Rfc2136Provider for Active Directory DNS with GSS-TSIG.

    host is the DC's FQDN: Kerberos asks for DNS/<host>, so an address cannot
    work. Credentials are the process's Kerberos ones: a ccache from kinit, or
    a client keytab in KRB5_CLIENT_KTNAME.

    Windows DNS signs nothing on zone transfers; they are authorised by the
    zone's SecureSecondaries list alone, so the read is unsigned and this
    host must be on that list. Every UPDATE is signed, and the zone must be
    "Secure only": under "Nonsecure and secure" AD takes the unsigned path and
    echoes our MIC back, which fails verification here.
    '''

    def __init__(self, id, host, *args, **kwargs):
        for key in ('key_name', 'key_secret', 'key_algorithm'):
            if kwargs.get(key) is not None:
                raise ValueError(f'{id}: {key} does not apply to GSS-TSIG')
        if _is_address(host):
            raise ValueError(f'{id}: host must be the DC FQDN, not {host}')
        super().__init__(id, host, *args, **kwargs)
        self.server_fqdn = host.rstrip('.')

    def _gss_keyring(self):
        import gssapi

        ctx = gssapi.SecurityContext(
            name=gssapi.Name(
                f'DNS@{self.server_fqdn}', gssapi.NameType.hostbased_service
            ),
            usage='initiate',
        )
        keyname = dns.name.from_text(f'{uuid.uuid4()}.{self.server_fqdn}')
        keyring = dns.tsig.GSSTSigAdapter(
            {keyname: dns.tsig.Key(keyname, ctx, dns.tsig.GSS_TSIG)}
        )
        token = ctx.step()
        while not ctx.complete:
            response = dns.query.tcp(
                _tkey_query(keyname, keyring, token),
                self.host,
                port=self.port,
                timeout=self.timeout,
            )
            if response.rcode() != dns.rcode.NOERROR:
                raise Rfc2136ProviderUpdateFailed(
                    f'TKEY {dns.rcode.to_text(response.rcode())}'
                )
            # Parsing the signed final reply already stepped the context
            # (GSSTSigAdapter.parse_tkey_and_step).
            if not ctx.complete:
                token = ctx.step(response.answer[0][0].key)
        return keyring, keyname

    def _apply(self, plan):
        desired = plan.desired
        keyring, keyname = self._gss_keyring()

        for batch in self._batch_changes(plan.changes):
            update = DnsUpdate(
                desired.name,
                keyring=keyring,
                keyname=keyname,
                keyalgorithm=dns.tsig.GSS_TSIG,
            )
            for change in batch:
                name, ttl, _type, rdatas = change.record.rrs
                if isinstance(change, Create):
                    update.add(name, ttl, _type, *rdatas)
                elif isinstance(change, Update):
                    update.replace(name, ttl, _type, *rdatas)
                else:
                    update.delete(name, _type, *rdatas)

            self.log.debug(
                '_apply: zone=%s, num_records=%d', desired.name, len(batch)
            )
            r = dns.query.tcp(
                update, self.host, port=self.port, timeout=self.timeout
            )
            if r.rcode() != dns.rcode.NOERROR:
                raise Rfc2136ProviderUpdateFailed(dns.rcode.to_text(r.rcode()))

        self.log.debug(
            '_apply: zone=%s, total_changes=%d', desired.name, len(plan.changes)
        )
        return True
