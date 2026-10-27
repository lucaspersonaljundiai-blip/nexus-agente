"""Explicit family startup from approved administrative JSON and existing env.

No lookup, file read, dependency import or external I/O occurs on import.
Configuration is not authorization: existing DB custody/owner still decide.
No new grant, secret store, provider, worker or automatic activation is added.
"""
from dataclasses import dataclass, fields
import json
import re
from urllib.parse import parse_qsl, urlsplit


def _text(value):
    return (type(value) is str and 1 <= len(value) <= 512
            and value == value.strip() and all(ord(c) >= 32 for c in value))


def _exact(value, names):
    if type(value) is not dict or set(value) != set(names):
        raise ValueError('Exact administrative configuration fields required')
    return value


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate configuration field')
        result[key] = value
    return result


@dataclass(frozen=True, repr=False)
class AdministrativeScope:
    sponsor_operator_id: str
    clinic_id: str
    calendar_id: str
    google_account: str
    service_id: str
    professional_id: str
    unit_id: str
    credential_ref: str

    def __post_init__(self):
        if not all(_text(getattr(self, f.name)) for f in fields(self)):
            raise ValueError('Invalid administrative scope')

    def mapping(self):
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass(frozen=True, repr=False)
class ApprovalPins:
    expected_source_ref: str
    expected_revision: int
    expected_config_digest: str

    def __post_init__(self):
        if (not _text(self.expected_source_ref)
                or type(self.expected_revision) is not int or self.expected_revision < 1
                or type(self.expected_config_digest) is not str
                or re.fullmatch('[0-9a-f]{64}', self.expected_config_digest) is None):
            raise ValueError('Invalid approval pins')

    def mapping(self):
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass(frozen=True, repr=False)
class FamilyHostConfiguration:
    routing_revision: str
    read_scope: AdministrativeScope
    write_scope: AdministrativeScope
    pins: ApprovalPins
    offer_ttl_seconds: int
    max_age_seconds: int

    def __post_init__(self):
        if (not _text(self.routing_revision)
                or type(self.read_scope) is not AdministrativeScope
                or type(self.write_scope) is not AdministrativeScope
                or type(self.pins) is not ApprovalPins
                or type(self.offer_ttl_seconds) is not int
                or not 1 <= self.offer_ttl_seconds <= 86400
                or type(self.max_age_seconds) is not int
                or not 1 <= self.max_age_seconds <= 300):
            raise ValueError('Invalid fixed family configuration')
        read, write = self.read_scope.mapping(), self.write_scope.mapping()
        if any(read[k] != write[k] for k in read if k != 'credential_ref'):
            raise ValueError('READ and WRITE administrative bindings differ')

    @classmethod
    def from_mapping(cls, value):
        d = _exact(value, (f.name for f in fields(cls)))
        scopes = {name: AdministrativeScope(**_exact(d[name],
                  (f.name for f in fields(AdministrativeScope))))
                  for name in ('read_scope', 'write_scope')}
        pins = ApprovalPins(**_exact(d['pins'], (f.name for f in fields(ApprovalPins))))
        return cls(d['routing_revision'], scopes['read_scope'], scopes['write_scope'],
                   pins, d['offer_ttl_seconds'], d['max_age_seconds'])


def load_configuration(path):
    """Read only the explicit operator-supplied administrative file (no secrets).

    Never derive this path or its contents from an HTTP request. The file carries
    existing identifiers/references, not executable callbacks or enable flags.
    """
    if type(path) is not str or not path:
        raise ValueError('Explicit administrative configuration path required')
    try:
        with open(path, 'rb') as handle:
            raw = handle.read(65537)
        if len(raw) > 65536:
            raise ValueError()
        return FamilyHostConfiguration.from_mapping(
            json.loads(raw.decode('utf-8'), object_pairs_hook=_unique))
    except (OSError, ValueError, TypeError, KeyError, UnicodeError):
        raise ValueError('Administrative configuration unavailable or invalid') from None


def load_bootstrap(environment, configuration):
    """Build actual host dependencies without connecting; never read os.environ.

    Uses only existing environment names and the existing storage implementation.
    Missing/malformed configuration is an error, never a synthetic substitute.
    """
    if type(configuration) is not FamilyHostConfiguration:
        raise ValueError('Typed family configuration required')
    required = ('NEXUS_META_POSTGRES_DSN', 'NEXUS_GOOGLE_ENCRYPTION_KEY_B64',
        'NEXUS_GOOGLE_INDEX_KEY_B64', 'NEXUS_META_APP_SECRET',
        'NEXUS_META_CLINIC_PHONE_IDS_JSON', 'NEXUS_META_EVENT_DIGEST_KEY',
        'NEXUS_META_TEST_PHONE_NUMBER_ID')
    try:
        selected = {key: environment[key] for key in required}
        if any(type(v) is not str or not v for v in selected.values()):
            raise ValueError()
        secret = selected['NEXUS_META_APP_SECRET'].encode('utf-8')
        digest = selected['NEXUS_META_EVENT_DIGEST_KEY'].encode('utf-8')
        phone = selected['NEXUS_META_TEST_PHONE_NUMBER_ID']
        # Existing custody connector explicitly uses sslmode=require, while
        # ingestion consumes this URI directly. Reject ambiguous/different TLS
        # policy instead of silently changing the URI or claiming equivalence.
        dsn = urlsplit(selected['NEXUS_META_POSTGRES_DSN'])
        query = parse_qsl(dsn.query, keep_blank_values=True, strict_parsing=True)
        if (dsn.scheme not in ('postgres', 'postgresql') or not dsn.hostname
                or dsn.fragment or [v for k, v in query if k == 'sslmode'] != ['require']):
            raise ValueError()
        if len(selected['NEXUS_META_CLINIC_PHONE_IDS_JSON']) > 65536:
            raise ValueError()
        routes = json.loads(selected['NEXUS_META_CLINIC_PHONE_IDS_JSON'], object_pairs_hook=_unique)
        if (len(secret) < 32 or len(digest) < 32 or type(routes) is not dict or not routes
                or any(not _text(k) or type(v) is not str or re.fullmatch('[0-9]{5,40}', v) is None
                       for k, v in routes.items())
                or len(set(routes.values())) != len(routes)
                or routes.get(configuration.read_scope.clinic_id) != phone):
            raise ValueError()
    except (KeyError, ValueError, TypeError, UnicodeError):
        raise ValueError('Existing family environment missing or invalid') from None
    from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
    dependencies = build_storage_dependencies(selected)
    return dict(connect=dependencies.connect, cipher=dependencies.cipher,
        index_key=dependencies.index_key, clock=dependencies.clock,
        app_secret=secret, clinic_phone_ids=routes,
        routing_revision=configuration.routing_revision,
        read_scope=configuration.read_scope.mapping(), write_scope=configuration.write_scope.mapping(),
        pins=configuration.pins.mapping(), max_age_seconds=configuration.max_age_seconds,
        ingest_options=dict(clinic_id=configuration.read_scope.clinic_id, digest_key=digest,
            test_phone_number_id=phone, dsn=selected['NEXUS_META_POSTGRES_DSN'],
            offer_ttl_seconds=configuration.offer_ttl_seconds))


def create_application(config_path=None, *, legacy_application=None, environment=None,
                       enabled=False, calendar_read=False, calendar_write=False):
    """Concrete startup caller; disabled does not read config, environment or keys.

    Enabled startup uses the extracted request-only legacy callable by default;
    a host may still inject its own reviewed callable. GET and other routes are
    delegated unchanged. The legacy handler reads its existing os.environ at
    request time: the optional environment argument here configures only family
    custody, not legacy GET/OAuth. No legacy worker-start hooks are imported.
    SEND is deliberately not exposed: existing separate sending authority stays off.
    """
    from family_launcher import configure_host, application
    if any(type(v) is not bool for v in (enabled, calendar_read, calendar_write)):
        raise ValueError('Explicit boolean execution gates required')
    if not enabled:
        configure_host(enabled=False, calendar_read=calendar_read, calendar_write=calendar_write)
        return application
    if legacy_application is None:
        from nexus_adaptacao.meta_webhook_application import application as legacy_application
    if not callable(legacy_application):
        raise ValueError('Safe legacy WSGI callable required for GET verification and other routes')
    configuration = load_configuration(config_path)
    if environment is None:
        import os
        environment = os.environ  # Explicit startup only; never module import.
    bootstrap = load_bootstrap(environment, configuration)
    configure_host(legacy_application=legacy_application, bootstrap=bootstrap,
                   enabled=True, calendar_read=calendar_read, calendar_write=calendar_write)
    return application
