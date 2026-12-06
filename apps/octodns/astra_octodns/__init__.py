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

import dns.exception
import dns.inet
import dns.message
import dns.name
import dns.query
import dns.rdata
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
    Rfc2136Provider for Active Directory DNS with GSS-TSIG that owns only what
    it writes, the way ddo-rfc2136 does.

    Every record it creates gets a TXT marker ``ddo-<type>.<name>`` with
    ``owned-by=<owner>``. Reading the zone, it sees only records carrying its
    own marker; AD's records (DCs, ``_msdcs``, client registrations) and other
    writers' do not exist for it. Each change is one UPDATE whose
    prerequisites the DC checks itself: a create needs the name and marker
    absent, an update or delete needs our marker present with our value.

    hosts are DC FQDNs, tried in order: Kerberos asks for DNS/<host>, so an
    address cannot work. Credentials are the process's Kerberos ones: a ccache
    from kinit, or a client keytab in KRB5_CLIENT_KTNAME.

    Windows DNS signs nothing on zone transfers; they are authorised by the
    zone's SecureSecondaries list alone, so the read is unsigned and this
    host must be on that list. Every UPDATE is signed, and the zone must be
    "Secure only": under "Nonsecure and secure" AD takes the unsigned path and
    echoes our MIC back, which fails verification here.
    '''

    SUPPORTS = {'A', 'AAAA', 'CNAME'}
    # The apex NS belongs to AD; it is never ours to manage.
    SUPPORTS_ROOT_NS = False

    def __init__(self, id, hosts, owner, *args, **kwargs):
        for key in ('key_name', 'key_secret', 'key_algorithm'):
            if kwargs.get(key) is not None:
                raise ValueError(f'{id}: {key} does not apply to GSS-TSIG')
        if isinstance(hosts, str):
            hosts = [hosts]
        hosts = [h.rstrip('.') for h in hosts]
        for host in hosts:
            if _is_address(host):
                raise ValueError(f'{id}: hosts must be DC FQDNs, not {host}')
        if not owner:
            raise ValueError(f'{id}: owner is required')
        super().__init__(id, hosts[0], *args, **kwargs)
        self.hosts = hosts
        self.owner = owner
        self._marker_value = f'"owned-by={owner}"'
        self._server = None
        # zone name -> (name, type) of rrsets AD holds that are not ours
        self._foreign = {}
        # zone name -> (name, type) whose marker is ours but whose data is gone,
        # e.g. after a delete that removed the record and not the marker
        self._orphans = {}

    # --- markers ---------------------------------------------------------

    @staticmethod
    def _marker_name(name, _type):
        label = f'ddo-{_type.lower()}'
        return f'{label}.{name}' if name else label

    @staticmethod
    def _parse_marker(name):
        '''(data name, type) a marker name stands for, or None.'''
        first, _, rest = name.partition('.')
        if not first.startswith('ddo-') or first.endswith('-wildcard'):
            return None
        return rest, first[4:].upper()

    # --- servers ---------------------------------------------------------

    def _servers(self):
        '''The DC that answered last, then the rest in order.'''
        if self._server in self.hosts:
            yield self._server
        for host in self.hosts:
            if host != self._server:
                yield host

    def _address(self, host):
        return self._host(host, self.ipv6)

    # --- read ------------------------------------------------------------

    def _transfer(self, zone_name):
        errors = []
        for host in self._servers():
            try:
                z = dns.zone.from_xfr(
                    dns.query.xfr(
                        self._address(host),
                        zone_name,
                        port=self.port,
                        timeout=self.timeout,
                        lifetime=self.timeout,
                        relativize=False,
                    ),
                    relativize=False,
                )
            except (DNSException, OSError, AxfrSourceZoneTransferFailed) as err:
                self.log.warning('AXFR from %s failed: %s', host, err)
                errors.append(f'{host}: {err}')
                continue
            self._server = host
            return z
        raise AxfrSourceZoneTransferFailed('; '.join(errors))

    def zone_records(self, zone, target):
        z = self._transfer(zone.name)
        origin = dns.name.from_text(zone.name)
        rrsets = {}
        mine = set()
        for name, ttl, rdata in z.iterate_rdatas():
            rel = name.relativize(origin).to_text()
            rel = '' if rel == '@' else rel
            rdtype = dns.rdatatype.to_text(rdata.rdtype)
            if rdtype == 'TXT':
                key = self._parse_marker(rel)
                if key and rdata.to_text() == self._marker_value:
                    mine.add(key)
                    continue
            if rdtype in self.SUPPORTS:
                rrsets.setdefault((rel, rdtype), []).append(
                    Rr(name.to_text(), rdtype, ttl, rdata.to_text())
                )
        self._foreign[zone.name] = set(rrsets) - mine
        self._orphans[zone.name] = mine - set(rrsets)
        return [rr for key in mine & set(rrsets) for rr in rrsets[key]]

    def _process_desired_zone(self, desired):
        foreign = self._foreign.get(desired.name, set())
        foreign_names = {name for name, _ in foreign}
        cnames = {name for name, _type in foreign if _type == 'CNAME'}
        for record in list(desired.records):
            if record.name.startswith('*'):
                reason = 'AD refuses wildcards over UPDATE'
            elif (record.name, record._type) in foreign or (
                record.name in cnames
                or (record._type == 'CNAME' and record.name in foreign_names)
            ):
                reason = 'AD already holds it without our marker'
            else:
                continue
            self.log.warning(
                'skipping %s %s: %s', record.fqdn, record._type, reason
            )
            desired.remove_record(record)
        return super()._process_desired_zone(desired)

    # --- write -----------------------------------------------------------

    def _gss_keyring(self, host):
        import gssapi

        ctx = gssapi.SecurityContext(
            name=gssapi.Name(f'DNS@{host}', gssapi.NameType.hostbased_service),
            usage='initiate',
        )
        # A bare label. With the DC's name appended (uuid.<dc>, as
        # community.general.nsupdate does) AD completes TKEY but then treats
        # every UPDATE as unsigned: REFUSED, our own MAC echoed back.
        keyname = dns.name.from_text(str(uuid.uuid4()))
        keyring = dns.tsig.GSSTSigAdapter(
            {keyname: dns.tsig.Key(keyname, ctx, dns.tsig.GSS_TSIG)}
        )
        token = ctx.step()
        while not ctx.complete:
            response = dns.query.tcp(
                _tkey_query(keyname, keyring, token),
                self._address(host),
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

    def _update_for(self, zone_name, change, keyring, keyname):
        record = change.record
        rrset = record.to_rrset()
        name = record.fqdn
        marker = self._marker_name(record.name, record._type)
        marker_fqdn = f'{marker}.{zone_name}'
        update = DnsUpdate(
            zone_name,
            keyring=keyring,
            keyname=keyname,
            keyalgorithm=dns.tsig.GSS_TSIG,
        )
        ours = dns.rdata.from_text('IN', 'TXT', self._marker_value)
        if isinstance(change, Create):
            update.absent(name, record._type)
            if (record.name, record._type) in self._orphans.get(zone_name, ()):
                update.present(marker_fqdn, ours)
            else:
                update.absent(marker_fqdn, 'TXT')
                update.add(marker_fqdn, rrset.ttl, ours)
            update.add(name, rrset.ttl, record._type, *rrset.rdatas)
        elif isinstance(change, Update):
            update.present(marker_fqdn, ours)
            update.replace(name, rrset.ttl, record._type, *rrset.rdatas)
        else:
            update.present(marker_fqdn, ours)
            update.delete(name, record._type)
            update.delete(marker_fqdn, 'TXT')
        return update

    def _apply(self, plan):
        zone_name = plan.desired.name
        pending = list(plan.changes)
        failed = []
        errors = []
        for host in self._servers():
            try:
                keyring, keyname = self._gss_keyring(host)
            except (DNSException, OSError, AxfrSourceZoneTransferFailed) as err:
                self.log.warning('GSS-TSIG with %s failed: %s', host, err)
                errors.append(f'{host}: {err}')
                continue
            address = self._address(host)
            while pending:
                change = pending[0]
                update = self._update_for(zone_name, change, keyring, keyname)
                try:
                    r = dns.query.tcp(
                        update, address, port=self.port, timeout=self.timeout
                    )
                except (dns.exception.Timeout, OSError) as err:
                    self.log.warning('UPDATE to %s failed: %s', host, err)
                    errors.append(f'{host}: {err}')
                    break
                pending.pop(0)
                if r.rcode() != dns.rcode.NOERROR:
                    rcode = dns.rcode.to_text(r.rcode())
                    self.log.error(
                        '%s %s %s refused by %s: %s',
                        change.__class__.__name__,
                        change.record.fqdn,
                        change.record._type,
                        host,
                        rcode,
                    )
                    failed.append(f'{change.record.fqdn} {rcode}')
            if not pending:
                self._server = host
                break
        if pending:
            raise Rfc2136ProviderUpdateFailed(
                f'no DC reachable: {"; ".join(errors)}'
            )
        if failed:
            raise Rfc2136ProviderUpdateFailed(', '.join(failed))
        return True
