#!/usr/bin/env python3
"""Synchronizes public schemas from Apicurio Registry v3 into Sourcemeta One.

This supervisor polls Apicurio Registry v3 over REST, discovers groups and
artifacts matching configurable label selectors (`PUBLIC_LABELS`) and optional
explicit groups (`PUBLIC_GROUPS`), writes a Sourcemeta One workspace, indexes
it atomically with `/usr/bin/sourcemeta-one-index`, and supervises
`/usr/bin/sourcemeta-one-server` with fail-safe rollback on indexing errors.

An internal admin HTTP server exposes `/healthz`, `/readyz`, `/status`,
`/metrics` (Prometheus exposition format), and `POST /reload`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects for log aggregation."""

    def format(self, record: logging.LogRecord) -> str:
        """Serializes a log record into compact JSON.

        Args:
            record: The log record produced by the logging subsystem.

        Returns:
            A single-line JSON string.
        """
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def setup_logging(level: str) -> logging.Logger:
    """Configures structured JSON logging to stdout.

    Args:
        level: Logging level name (for example, ``"INFO"`` or ``"DEBUG"``).

    Returns:
        Configured logger instance.
    """
    logger = logging.getLogger("apicurio-one-sync")
    logger.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    return logger


def log_event(
    logger: logging.Logger, level: int, msg: str, **fields: Any
) -> None:
    """Emits a structured log event with additional JSON fields.

    Args:
        logger: Target logger.
        level: Numeric logging level (for example, ``logging.INFO``).
        msg: Short machine-readable event name.
        **fields: Additional key-value pairs attached to the JSON log entry.
    """
    logger.log(level, msg, extra={"extra_fields": fields})


def _parse_csv(raw: str) -> tuple[str, ...]:
    """Splits a comma-separated string into trimmed non-empty tokens."""
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _parse_bool(raw: str) -> bool:
    """Parses a common boolean environment string."""
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class LabelSelector:
    """Matches an Apicurio group or artifact label dictionary.

    Attributes:
        key: Label key to match.
        value: Required label value, or ``None`` to match any value for ``key``.
    """

    key: str
    value: str | None = None

    def matches(self, labels: dict[str, str]) -> bool:
        """Checks whether ``labels`` satisfies this selector.

        Args:
            labels: Mapping of Apicurio label keys to values.

        Returns:
            True if the label selector matches, False otherwise.
        """
        if self.key not in labels:
            return False
        if self.value is None:
            return True
        return labels[self.key] == self.value

    def to_query_param(self) -> str:
        """Formats this selector for Apicurio v3 ``labels`` query parameters.

        Returns:
            ``"key:value"`` when a value is pinned, otherwise ``"key"``.
        """
        if self.value is None:
            return self.key
        return f"{self.key}:{self.value}"

    def __str__(self) -> str:
        if self.value is None:
            return self.key
        return f"{self.key}={self.value}"


def parse_label_selectors(raw: str) -> tuple[LabelSelector, ...]:
    """Parses comma-separated label selectors (``key=value`` or bare ``key``).

    Args:
        raw: Comma-separated selector list, such as
            ``"visibility=public,public=true,public"``.

    Returns:
        Tuple of parsed ``LabelSelector`` objects.
    """
    selectors: list[LabelSelector] = []
    for token in _parse_csv(raw):
        if "=" in token:
            key, val = token.split("=", 1)
            key = key.strip()
            val = val.strip()
            if key:
                selectors.append(LabelSelector(key=key, value=val))
        elif ":" in token:
            key, val = token.split(":", 1)
            key = key.strip()
            val = val.strip()
            if key:
                selectors.append(LabelSelector(key=key, value=val))
        else:
            selectors.append(LabelSelector(key=token, value=None))
    return tuple(selectors)


@dataclass(frozen=True)
class Config:
    """Runtime configuration loaded from environment variables."""

    apicurio_url: str
    public_url: str
    apicurio_api_key: str = ""
    apicurio_auth_header: str = "X-Api-Key"
    apicurio_auth_scheme: str = ""
    public_labels: tuple[LabelSelector, ...] = (
        LabelSelector("visibility", "public"),
        LabelSelector("public", "true"),
        LabelSelector("public", ""),
    )
    public_groups: tuple[str, ...] = ()
    excluded_artifacts: tuple[str, ...] = ("index",)
    artifact_types: tuple[str, ...] = ("JSON", "OPENAPI")
    branch_pattern: str = r"^v[0-9]+$"
    default_dialect: str = "https://json-schema.org/draft/2020-12/schema"
    site_name: str = "AstraTeam Public"
    site_description: str = "Public JSON Schema catalog"
    action_title: str = ""
    action_icon: str = "box-seam"
    action_url: str = ""
    hide_vendor_footer: bool = True
    hide_self_directory: bool = False
    footer_text: str = ""
    footer_link_title: str = ""
    footer_link_url: str = ""
    brand_logo_svg_data_uri: str = ""
    favicon_data_uri: str = ""
    html_head_extra: str = ""
    scalar_enabled: bool = True
    scalar_theme: str = "default"
    scalar_bundle_path: Path = Path("/usr/local/share/scalar/standalone.js")
    sync_interval_seconds: float = 15.0
    http_timeout_seconds: float = 15.0
    http_retries: int = 3
    server_port: int = 8000
    admin_port: int = 8081
    work_dir: Path = Path("/tmp/sourcemeta-sync")
    index_bin: str = "/usr/bin/sourcemeta-one-index"
    server_bin: str = "/usr/bin/sourcemeta-one-server"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> Config:
        """Builds a ``Config`` instance from process environment variables.

        Returns:
            Validated ``Config`` instance.

        Raises:
            ValueError: If ``APICURIO_URL`` or ``PUBLIC_URL`` is missing.
        """
        api_key = os.environ.get("APICURIO_API_KEY", "").strip()
        api_key_file = os.environ.get("APICURIO_API_KEY_FILE", "").strip()
        if not api_key and api_key_file:
            api_key = Path(api_key_file).read_text(encoding="utf-8").strip()

        apicurio_url = os.environ.get("APICURIO_URL", "").strip().rstrip("/")
        public_url = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
        if not apicurio_url:
            raise ValueError("APICURIO_URL environment variable is required")
        if not public_url:
            raise ValueError("PUBLIC_URL environment variable is required")

        raw_labels = os.environ.get("PUBLIC_LABELS", "").strip()
        if raw_labels:
            public_labels = parse_label_selectors(raw_labels)
        else:
            legacy_key = os.environ.get("VISIBILITY_LABEL_KEY", "").strip()
            legacy_val = os.environ.get("VISIBILITY_LABEL_VALUE", "").strip()
            if legacy_key:
                public_labels = (
                    LabelSelector(
                        key=legacy_key,
                        value=legacy_val if legacy_val else None,
                    ),
                )
            else:
                public_labels = parse_label_selectors(
                    "visibility=public,public=true,public"
                )

        return cls(
            apicurio_url=apicurio_url,
            public_url=public_url,
            apicurio_api_key=api_key,
            apicurio_auth_header=os.environ.get(
                "APICURIO_AUTH_HEADER", "X-Api-Key"
            ).strip(),
            apicurio_auth_scheme=os.environ.get(
                "APICURIO_AUTH_SCHEME", ""
            ).strip(),
            public_labels=public_labels,
            public_groups=_parse_csv(os.environ.get("PUBLIC_GROUPS", "")),
            excluded_artifacts=_parse_csv(
                os.environ.get("EXCLUDED_ARTIFACTS", "index")
            ),
            artifact_types=tuple(
                t.upper()
                for t in _parse_csv(
                    os.environ.get("ARTIFACT_TYPES", "JSON,OPENAPI")
                )
            ),
            branch_pattern=os.environ.get(
                "BRANCH_PATTERN", r"^v[0-9]+$"
            ).strip(),
            default_dialect=os.environ.get(
                "DEFAULT_DIALECT",
                "https://json-schema.org/draft/2020-12/schema",
            ).strip(),
            site_name=os.environ.get("SITE_NAME", "AstraTeam Public").strip(),
            site_description=os.environ.get(
                "SITE_DESCRIPTION", "Public JSON Schema catalog"
            ).strip(),
            action_title=os.environ.get("ACTION_TITLE", "").strip(),
            action_icon=os.environ.get("ACTION_ICON", "box-seam").strip(),
            action_url=os.environ.get("ACTION_URL", "").strip(),
            hide_vendor_footer=_parse_bool(
                os.environ.get("HIDE_VENDOR_FOOTER", "true")
            ),
            hide_self_directory=_parse_bool(
                os.environ.get("HIDE_SELF_DIRECTORY", "false")
            ),
            footer_text=os.environ.get("FOOTER_TEXT", "").strip(),
            footer_link_title=os.environ.get("FOOTER_LINK_TITLE", "").strip(),
            footer_link_url=os.environ.get("FOOTER_LINK_URL", "").strip(),
            brand_logo_svg_data_uri=os.environ.get(
                "BRAND_LOGO_DATA_URI", ""
            ).strip(),
            favicon_data_uri=os.environ.get("FAVICON_DATA_URI", "").strip(),
            html_head_extra=os.environ.get("HTML_HEAD", "").strip(),
            scalar_enabled=_parse_bool(
                os.environ.get("SCALAR_ENABLED", "true")
            ),
            scalar_theme=os.environ.get("SCALAR_THEME", "default").strip()
            or "default",
            scalar_bundle_path=Path(
                os.environ.get(
                    "SCALAR_BUNDLE_PATH",
                    "/usr/local/share/scalar/standalone.js",
                )
            ),
            sync_interval_seconds=float(
                os.environ.get("SYNC_INTERVAL_SECONDS", "15")
            ),
            http_timeout_seconds=float(
                os.environ.get("HTTP_TIMEOUT_SECONDS", "15")
            ),
            http_retries=int(os.environ.get("HTTP_RETRIES", "3")),
            server_port=int(os.environ.get("SOURCEMETA_ONE_PORT", "8000")),
            admin_port=int(os.environ.get("ADMIN_PORT", "8081")),
            work_dir=Path(os.environ.get("WORK_DIR", "/tmp/sourcemeta-sync")),
            index_bin=os.environ.get(
                "INDEX_BIN", "/usr/bin/sourcemeta-one-index"
            ),
            server_bin=os.environ.get(
                "SERVER_BIN", "/usr/bin/sourcemeta-one-server"
            ),
            log_level=os.environ.get("LOG_LEVEL", "INFO"),
        )


@dataclass(frozen=True)
class SchemaDocument:
    """Represents a single schema file ready to be indexed by Sourcemeta One."""

    group_id: str
    artifact_id: str
    branch: str
    artifact_type: str
    relative_path: str
    content: bytes


@dataclass(frozen=True)
class GroupMetadata:
    """Stores Apicurio group metadata used to populate Sourcemeta One."""

    group_id: str
    description: str = ""
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class SyncState:
    """Thread-safe observability state exposed via ``/status`` and ``/metrics``."""

    started_at: float = field(default_factory=time.time)
    last_sync_at: float | None = None
    last_success_at: float | None = None
    last_error: str | None = None
    last_index_duration_seconds: float = 0.0
    snapshot_sha256: str = ""
    collections: list[str] = field(default_factory=list)
    schemas: list[str] = field(default_factory=list)
    catalog_entries: list[dict[str, str]] = field(default_factory=list)
    sync_runs_total: int = 0
    sync_errors_total: int = 0
    reloads_total: int = 0
    server_restarts_total: int = 0
    server_pid: int | None = None
    active_slot: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class ApicurioClient:
    """Minimal read-only client for Apicurio Registry Core REST API v3."""

    def __init__(self, config: Config, logger: logging.Logger) -> None:
        """Initializes the Apicurio API client.

        Args:
            config: Runtime configuration containing base URL and credentials.
            logger: Structured logger instance.
        """
        self.config = config
        self.logger = logger
        self.base = f"{config.apicurio_url}/apis/registry/v3"

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.config.apicurio_api_key:
            val = self.config.apicurio_api_key
            if self.config.apicurio_auth_scheme:
                val = f"{self.config.apicurio_auth_scheme} {val}"
            headers[self.config.apicurio_auth_header] = val
        return headers

    def _get_bytes(self, path: str, accept: str = "application/json") -> bytes:
        url = f"{self.base}{path}"
        headers = self._headers()
        headers["Accept"] = accept
        last_err: Exception | None = None
        for attempt in range(1, self.config.http_retries + 1):
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(
                    req, timeout=self.config.http_timeout_seconds
                ) as resp:
                    return resp.read()
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")[:300]
                if exc.code in (401, 403, 404):
                    raise RuntimeError(
                        f"GET {path} -> HTTP {exc.code}: {body}"
                    ) from exc
                last_err = RuntimeError(
                    f"GET {path} -> HTTP {exc.code}: {body}"
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            if attempt < self.config.http_retries:
                time.sleep(min(2.0 ** (attempt - 1), 4.0))
        raise RuntimeError(
            f"GET {path} failed after {self.config.http_retries} tries: "
            f"{last_err}"
        )

    def _get_json(self, path: str) -> dict[str, Any]:
        raw = self._get_bytes(path, accept="application/json")
        return json.loads(raw.decode("utf-8"))

    def _paginate(
        self, path: str, items_key: str, extra_params: str = ""
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        limit = 100
        offset = 0
        sep = "&" if "?" in path else "?"
        while True:
            query = f"{path}{sep}limit={limit}&offset={offset}"
            if extra_params:
                query = f"{query}&{extra_params}"
            data = self._get_json(query)
            batch = data.get(items_key, [])
            if not isinstance(batch, list):
                break
            results.extend(batch)
            total = data.get("count", len(results))
            offset += len(batch)
            if not batch or offset >= total:
                break
        return results

    def list_groups(self) -> list[GroupMetadata]:
        """Lists all non-default groups in Apicurio Registry.

        Returns:
            List of ``GroupMetadata`` entries.
        """
        raw_groups = self._paginate("/groups", "groups")
        groups: list[GroupMetadata] = []
        for item in raw_groups:
            gid = item.get("groupId")
            if not gid or gid == "default":
                continue
            groups.append(
                GroupMetadata(
                    group_id=gid,
                    description=str(item.get("description") or ""),
                    labels=dict(item.get("labels") or {}),
                )
            )
        return groups

    def get_group(self, group_id: str) -> GroupMetadata | None:
        """Fetches metadata for a single group.

        Args:
            group_id: Apicurio group identifier.

        Returns:
            ``GroupMetadata`` if accessible, otherwise ``None``.
        """
        encoded = urllib.parse.quote(group_id, safe="")
        try:
            data = self._get_json(f"/groups/{encoded}")
        except RuntimeError:
            return None
        return GroupMetadata(
            group_id=group_id,
            description=str(data.get("description") or ""),
            labels=dict(data.get("labels") or {}),
        )

    def list_group_artifacts(self, group_id: str) -> list[dict[str, Any]]:
        """Lists all artifacts within a group.

        Args:
            group_id: Apicurio group identifier.

        Returns:
            Raw artifact metadata dictionaries.
        """
        encoded = urllib.parse.quote(group_id, safe="")
        return self._paginate(f"/groups/{encoded}/artifacts", "artifacts")

    def search_artifacts_by_selector(
        self, selector: LabelSelector
    ) -> list[dict[str, Any]]:
        """Searches artifacts matching a label selector.

        Args:
            selector: Label selector (``key=value`` or bare ``key``).

        Returns:
            Raw matching artifact metadata dictionaries.
        """
        label_param = urllib.parse.quote(selector.to_query_param(), safe=":")
        return self._paginate(
            "/search/artifacts",
            "artifacts",
            extra_params=f"labels={label_param}",
        )

    def list_branches(self, group_id: str, artifact_id: str) -> list[str]:
        """Lists branch identifiers for an artifact.

        Args:
            group_id: Apicurio group identifier.
            artifact_id: Apicurio artifact identifier.

        Returns:
            List of branch IDs.
        """
        g_enc = urllib.parse.quote(group_id, safe="")
        a_enc = urllib.parse.quote(artifact_id, safe="")
        items = self._paginate(
            f"/groups/{g_enc}/artifacts/{a_enc}/branches", "branches"
        )
        return [str(b["branchId"]) for b in items if b.get("branchId")]

    def fetch_branch_content(
        self, group_id: str, artifact_id: str, branch: str
    ) -> bytes:
        """Downloads the raw content at the tip of an artifact branch.

        Args:
            group_id: Apicurio group identifier.
            artifact_id: Apicurio artifact identifier.
            branch: Branch identifier (for example, ``"v1"`` or ``"latest"``).

        Returns:
            Raw schema content bytes.
        """
        g_enc = urllib.parse.quote(group_id, safe="")
        a_enc = urllib.parse.quote(artifact_id, safe="")
        b_enc = urllib.parse.quote(f"branch={branch}", safe="=")
        return self._get_bytes(
            f"/groups/{g_enc}/artifacts/{a_enc}/versions/{b_enc}/content",
            accept="application/json, */*",
        )


def matches_any_selector(
    labels: dict[str, str], selectors: tuple[LabelSelector, ...]
) -> bool:
    """Returns True if ``labels`` satisfies at least one selector."""
    return any(sel.matches(labels) for sel in selectors)


def normalize_schema_content(
    raw: bytes,
    public_url: str,
    group_id: str,
    relative_path: str,
    artifact_type: str,
    logger: logging.Logger,
) -> bytes | None:
    """Validates JSON syntax and rebases foreign ``$id`` URIs if required.

    Sourcemeta One rejects schemas declaring a ``$id`` outside their collection
    ``baseUri``. Matching ``$id`` values are preserved byte-for-byte.

    Args:
        raw: Raw content bytes fetched from Apicurio.
        public_url: Public origin URL configured for Sourcemeta One.
        group_id: Collection / Apicurio group name.
        relative_path: Path of the file within the collection directory.
        artifact_type: Apicurio artifact type (for example, ``"JSON"``).
        logger: Structured logger instance.

    Returns:
        Normalized UTF-8 JSON bytes, or ``None`` if the payload is not a JSON
        object.
    """
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        log_event(
            logger,
            logging.WARNING,
            "skipping_non_json_schema",
            group=group_id,
            path=relative_path,
            error=str(exc),
        )
        return None

    if not isinstance(doc, dict):
        log_event(
            logger,
            logging.WARNING,
            "skipping_non_object_schema",
            group=group_id,
            path=relative_path,
        )
        return None

    if artifact_type == "JSON":
        expected_prefix = f"{public_url}/{group_id}/"
        current_id = doc.get("$id")
        if isinstance(current_id, str) and not current_id.startswith(
            expected_prefix
        ):
            rebased_id = f"{public_url}/{group_id}/{relative_path}"
            log_event(
                logger,
                logging.WARNING,
                "rebasing_foreign_schema_id",
                group=group_id,
                path=relative_path,
                original_id=current_id,
                rebased_id=rebased_id,
            )
            doc["$id"] = rebased_id
            return (
                json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
            ).encode("utf-8")

    return raw


def discover_public_schemas(
    client: ApicurioClient,
    config: Config,
    logger: logging.Logger,
) -> tuple[dict[str, GroupMetadata], list[SchemaDocument]]:
    """Discovers all schemas eligible for publication from Apicurio Registry.

    A schema is eligible if its group is listed in ``config.public_groups``,
    its group carries a label matching ``config.public_labels``, or the
    artifact itself carries a label matching ``config.public_labels``.

    Args:
        client: Apicurio REST client.
        config: Runtime configuration.
        logger: Structured logger instance.

    Returns:
        A tuple ``(used_groups, documents)`` containing metadata for non-empty
        collections and the list of normalized schema documents.
    """
    branch_re = re.compile(config.branch_pattern)
    excluded = set(config.excluded_artifacts)
    allowed_types = set(config.artifact_types)

    groups_meta: dict[str, GroupMetadata] = {}
    public_group_ids: set[str] = set(config.public_groups)

    try:
        for grp in client.list_groups():
            groups_meta[grp.group_id] = grp
            if matches_any_selector(grp.labels, config.public_labels):
                public_group_ids.add(grp.group_id)
    except RuntimeError as exc:
        log_event(
            logger,
            logging.WARNING,
            "list_groups_unavailable_falling_back_to_configured_groups",
            error=str(exc),
            public_groups=list(config.public_groups),
        )
        for gid in config.public_groups:
            meta = client.get_group(gid)
            groups_meta[gid] = meta or GroupMetadata(group_id=gid)

    targets: dict[tuple[str, str], str] = {}

    for gid in sorted(public_group_ids):
        if gid not in groups_meta:
            groups_meta[gid] = client.get_group(gid) or GroupMetadata(
                group_id=gid
            )
        try:
            artifacts = client.list_group_artifacts(gid)
        except RuntimeError as exc:
            log_event(
                logger,
                logging.WARNING,
                "list_group_artifacts_failed",
                group=gid,
                error=str(exc),
            )
            continue
        for art in artifacts:
            aid = str(art.get("artifactId") or "")
            atype = str(art.get("artifactType") or "").upper()
            if not aid or aid in excluded or atype not in allowed_types:
                continue
            targets[(gid, aid)] = atype

    for selector in config.public_labels:
        try:
            labeled = client.search_artifacts_by_selector(selector)
        except RuntimeError as exc:
            log_event(
                logger,
                logging.WARNING,
                "search_labeled_artifacts_failed",
                selector=str(selector),
                error=str(exc),
            )
            continue
        for art in labeled:
            gid = str(art.get("groupId") or "")
            aid = str(art.get("artifactId") or "")
            atype = str(art.get("artifactType") or "").upper()
            if not gid or gid == "default" or not aid or aid in excluded:
                continue
            if atype not in allowed_types:
                continue
            if gid not in groups_meta:
                groups_meta[gid] = client.get_group(gid) or GroupMetadata(
                    group_id=gid
                )
            targets[(gid, aid)] = atype

    docs: list[SchemaDocument] = []
    for (gid, aid), atype in sorted(targets.items()):
        try:
            branches = client.list_branches(gid, aid)
        except RuntimeError as exc:
            log_event(
                logger,
                logging.WARNING,
                "list_branches_failed",
                group=gid,
                artifact=aid,
                error=str(exc),
            )
            continue

        matched = sorted(b for b in branches if branch_re.match(b))
        if not matched and "latest" in branches:
            matched = ["latest"]
        if not matched:
            continue

        ext = ".schema.json" if atype == "JSON" else ".json"
        for branch in matched:
            rel_path = (
                f"{aid}{ext}" if branch == "latest" else f"{branch}/{aid}{ext}"
            )
            try:
                raw = client.fetch_branch_content(gid, aid, branch)
            except RuntimeError as exc:
                log_event(
                    logger,
                    logging.WARNING,
                    "fetch_branch_content_failed",
                    group=gid,
                    artifact=aid,
                    branch=branch,
                    error=str(exc),
                )
                continue
            normalized = normalize_schema_content(
                raw, config.public_url, gid, rel_path, atype, logger
            )
            if normalized is None:
                continue
            docs.append(
                SchemaDocument(
                    group_id=gid,
                    artifact_id=aid,
                    branch=branch,
                    artifact_type=atype,
                    relative_path=rel_path,
                    content=normalized,
                )
            )

    used_groups = {
        d.group_id: groups_meta.get(d.group_id, GroupMetadata(d.group_id))
        for d in docs
    }
    return used_groups, docs


def build_html_head(config: Config) -> str:
    """Generates custom ``<head>`` HTML for branding and footer replacement.

    Args:
        config: Runtime configuration with branding flags and URIs.

    Returns:
        Concatenated ``<style>``, ``<script>``, and extra HTML snippets.
    """
    css_rules: list[str] = []
    js_lines: list[str] = []

    if config.hide_vendor_footer:
        css_rules.append("footer > * { display: none !important; }")
        css_rules.append(
            "footer .custom-brand-footer { display: flex !important; "
            "width: 100%; justify-content: space-between; "
            "align-items: center; gap: 1rem; flex-wrap: wrap; }"
        )
        footer_left = config.footer_text or f"{config.site_name} Schemas"
        link_snippet = ""
        if config.footer_link_title and config.footer_link_url:
            link_snippet = (
                "var r=document.createElement('small');"
                "var a=document.createElement('a');"
                "a.className='text-secondary text-decoration-none';"
                f"a.href={json.dumps(config.footer_link_url)};"
                f"a.textContent={json.dumps(config.footer_link_title)};"
                "r.appendChild(a);wrap.appendChild(r);"
            )
        js_lines.append(
            "document.addEventListener('DOMContentLoaded',function(){"
            "var f=document.querySelector('footer');if(!f)return;"
            "f.innerHTML='';"
            "var wrap=document.createElement('div');"
            "wrap.className='custom-brand-footer';"
            "var l=document.createElement('small');"
            "l.className='text-secondary';"
            f"l.textContent={json.dumps(footer_left)};wrap.appendChild(l);"
            f"{link_snippet}"
            "f.appendChild(wrap);});"
        )

    if config.brand_logo_svg_data_uri:
        safe_uri = config.brand_logo_svg_data_uri.replace("'", "%27")
        css_rules.append(
            "a.navbar-brand::before {"
            "content: ''; display: inline-block; width: 22px; height: 22px; "
            "margin-right: 10px; "
            f"background: url('{safe_uri}') center/contain no-repeat; "
            "flex-shrink: 0; }"
        )

    if config.favicon_data_uri:
        js_lines.append(
            "(function(){"
            "document.querySelectorAll(\"link[rel*='icon']\").forEach("
            "function(el){el.remove();});"
            "var l=document.createElement('link');l.rel='icon';"
            "l.type='image/svg+xml';"
            f"l.href={json.dumps(config.favicon_data_uri)};"
            "document.head.appendChild(l);})();"
        )

    if config.hide_self_directory:
        js_lines.append(
            "document.addEventListener('DOMContentLoaded',function(){"
            "document.querySelectorAll('h2,h3,h4,h5,h6,p,div').forEach("
            "function(el){"
            "if(el.children.length===0 && el.textContent && "
            "el.textContent.trim()==='Special directories'){"
            "var tbl=el.nextElementSibling;"
            "if(tbl)tbl.style.display='none';el.style.display='none';"
            "}});});"
        )

    if config.scalar_enabled:
        js_lines.append(_build_scalar_tabs_script())

    parts: list[str] = []
    if css_rules:
        parts.append(f"<style>{''.join(css_rules)}</style>")
    if js_lines:
        parts.append(f"<script>{''.join(js_lines)}</script>")
    if config.html_head_extra:
        parts.append(config.html_head_extra)
    return "".join(parts)


_VALID_DOC_PATH_RE = re.compile(
    r"^/[a-zA-Z0-9._-]+(?:/[a-zA-Z0-9._-]+){1,3}$"
)


def is_valid_doc_path(doc_path: str) -> bool:
    """Validates a portal document path for Scalar API Reference rendering.

    Args:
        doc_path: Normalized path such as ``"/playground/v1/payments-api"``.

    Returns:
        True if the path is well-formed and does not reference ``/self/``.
    """
    if not _VALID_DOC_PATH_RE.match(doc_path):
        return False
    if doc_path.startswith("/self/") or doc_path == "/self":
        return False
    segments = doc_path.strip("/").split("/")
    return all(seg not in ("", ".", "..") for seg in segments)


def _build_scalar_tabs_script() -> str:
    """Returns client-side JS that integrates Scalar into OpenAPI pages."""
    return (
        "document.addEventListener('DOMContentLoaded',function(){"
        "var getBtn=Array.prototype.find.call("
        "document.querySelectorAll('a.btn'),function(a){"
        "return a.textContent&&a.textContent.trim()==='Get OpenAPI';});"
        "var tabGroup=document.querySelector("
        "'[data-sourcemeta-ui-tab-group=\"details\"]');"
        "if(!getBtn||!tabGroup)return;"
        "var href=getBtn.getAttribute('href')||'';"
        "var docPath=href.replace(/\\.json(\\?.*)?$/,'');"
        "if(!docPath||docPath.charAt(0)!=='/')return;"
        "if(getBtn.parentElement&&!document.getElementById('scalar-fs-btn')){"
        "var fs=document.createElement('a');"
        "fs.id='scalar-fs-btn';"
        "fs.href='/docs'+docPath;"
        "fs.target='_blank';fs.rel='noopener noreferrer';"
        "fs.className='btn btn-outline-dark ms-2 d-inline-flex "
        "align-items-center align-middle gap-2';"
        "fs.setAttribute('role','button');"
        "fs.innerHTML='<svg viewBox=\"0 0 16 16\" width=\"13\" height=\"13\" "
        "fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.6\" "
        "stroke-linecap=\"round\" stroke-linejoin=\"round\" "
        "aria-hidden=\"true\"><path d=\"M6 2.5H2.5V6\"/><path "
        "d=\"M10 2.5h3.5V6\"/><path d=\"M13.5 10v3.5H10\"/>"
        "<path d=\"M2.5 10v3.5H6\"/></svg><span>Fullscreen Docs</span>';"
        "getBtn.parentElement.appendChild(fs);}"
        "var nav=tabGroup.querySelector('ul.nav.nav-tabs');"
        "if(!nav)return;"
        "function makeTab(id,label){"
        "var li=document.createElement('li');li.className='nav-item';"
        "var b=document.createElement('button');b.className='nav-link';"
        "b.type='button';b.setAttribute('role','tab');"
        "b.setAttribute('data-sourcemeta-ui-tab-target',id);"
        "var sp=document.createElement('span');sp.textContent=label;"
        "b.appendChild(sp);li.appendChild(b);return li;}"
        "var srcLi=makeTab('source','Source');"
        "var refLi=makeTab('reference','API Reference');"
        "nav.insertBefore(srcLi,nav.firstChild);"
        "nav.insertBefore(refLi,nav.firstChild);"
        "var refPane=document.createElement('div');"
        "refPane.setAttribute('data-sourcemeta-ui-tab-id','reference');"
        "refPane.className='d-none';"
        "var iframe=document.createElement('iframe');"
        "iframe.src='/docs'+docPath+'?embed=1';"
        "iframe.title='API Reference';"
        "iframe.loading='eager';"
        "iframe.style.cssText='width:100%;height:78vh;min-height:680px;"
        "border:1px solid #dee2e6;border-radius:6px;background:#ffffff;"
        "display:block;';"
        "refPane.appendChild(iframe);"
        "var srcPane=document.createElement('div');"
        "srcPane.setAttribute('data-sourcemeta-ui-tab-id','source');"
        "srcPane.className='d-none';"
        "var schemaEl=document.getElementById('schema');"
        "if(schemaEl){schemaEl.style.maxHeight='72vh';"
        "srcPane.appendChild(schemaEl);}"
        "var firstPane=tabGroup.querySelector('[data-sourcemeta-ui-tab-id]');"
        "tabGroup.insertBefore(srcPane,firstPane);"
        "tabGroup.insertBefore(refPane,firstPane);"
        "var btns=tabGroup.querySelectorAll('[data-sourcemeta-ui-tab-target]');"
        "var panes=tabGroup.querySelectorAll('[data-sourcemeta-ui-tab-id]');"
        "function activate(id,pushUrl){"
        "btns.forEach(function(b){"
        "b.classList.toggle('active',"
        "b.getAttribute('data-sourcemeta-ui-tab-target')===id);});"
        "panes.forEach(function(p){"
        "p.classList.toggle('d-none',"
        "p.getAttribute('data-sourcemeta-ui-tab-id')!==id);});"
        "if(pushUrl){var u=new URL(window.location);"
        "u.searchParams.set('tab',id);"
        "window.history.replaceState({},'',u);}}"
        "btns.forEach(function(b){b.addEventListener('click',function(){"
        "activate(b.getAttribute('data-sourcemeta-ui-tab-target'),true);});});"
        "tabGroup.querySelectorAll('[data-sourcemeta-ui-editor-highlight]')"
        ".forEach(function(el){el.addEventListener('click',function(){"
        "activate('source',true);});});"
        "var reqTab=new URL(window.location).searchParams.get('tab');"
        "var validTab=Array.prototype.some.call(btns,function(b){"
        "return b.getAttribute('data-sourcemeta-ui-tab-target')===reqTab;});"
        "activate(validTab?reqTab:'reference',false);});"
    )


def render_scalar_docs_html(
    config: Config, doc_path: str, embedded: bool = False
) -> str:
    """Renders the self-hosted Scalar API Reference HTML page for an OpenAPI spec.

    Args:
        config: Runtime configuration with branding and Scalar theme settings.
        doc_path: Portal path such as ``"/playground/v1/payments-api"``.
        embedded: If True, omits the top bar and locks light mode for seamless
            embedding inside Sourcemeta One's white page.

    Returns:
        Complete HTML5 document string.
    """
    spec_url = f"{doc_path}.json?bundle=1"
    title = f"{doc_path.strip('/')} · {config.site_name} API Reference"
    escaped_title = html.escape(title)
    escaped_doc_path = html.escape(doc_path)
    escaped_spec_url = html.escape(spec_url)
    escaped_site = html.escape(config.site_name)

    favicon_tag = ""
    if config.favicon_data_uri:
        favicon_tag = (
            '<link rel="icon" type="image/svg+xml" '
            f'href="{html.escape(config.favicon_data_uri)}">'
        )

    scalar_opts: dict[str, Any] = {
        "url": spec_url,
        "theme": config.scalar_theme,
        "darkMode": False,
        "showSidebar": True,
        "hideClientButton": False,
        "defaultOpenAllTags": True,
    }
    header_html = ""
    header_css = ""
    if embedded:
        scalar_opts["forceDarkModeState"] = "light"
        scalar_opts["hideDarkModeToggle"] = True
    else:
        scalar_opts["hideDarkModeToggle"] = False
        scalar_opts["customCss"] = ":root { --scalar-header-height: 48px; }"
        logo_img = ""
        if config.brand_logo_svg_data_uri:
            logo_img = (
                f'<img src="{html.escape(config.brand_logo_svg_data_uri)}" '
                'alt="" width="20" height="20" style="display:block;">'
            )
        registry_link = ""
        if config.action_title and config.action_url:
            registry_link = (
                f'<a class="at-btn at-btn-dark" '
                f'href="{html.escape(config.action_url)}">'
                f"{html.escape(config.action_title)}</a>"
            )
        header_css = (
            ".at-bar{position:sticky;top:0;z-index:100;height:48px;"
            "padding:0 20px;background:#ffffff;border-bottom:1px solid #e2e8f0;"
            "display:flex;align-items:center;justify-content:space-between;"
            "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;"
            "font-size:14px;}"
            ".at-left,.at-right{display:flex;align-items:center;gap:12px;}"
            ".at-brand{display:inline-flex;align-items:center;gap:8px;"
            "color:#0f172a;text-decoration:none;font-weight:600;}"
            ".at-sep{color:#cbd5e1;}"
            ".at-link{color:#475569;text-decoration:none;font-weight:500;}"
            ".at-link:hover{color:#0f172a;}"
            ".at-btn{display:inline-flex;align-items:center;padding:5px 10px;"
            "border-radius:6px;text-decoration:none;font-size:13px;"
            "font-weight:500;border:1px solid #cbd5e1;color:#0f172a;"
            "background:#ffffff;}"
            ".at-btn:hover{background:#f8fafc;}"
            ".at-btn-dark{background:#111827;border-color:#111827;"
            "color:#ffffff;}"
            ".at-btn-dark:hover{background:#1f2937;}"
        )
        header_html = (
            '<header class="at-bar">'
            '<div class="at-left">'
            f'<a class="at-brand" href="/">{logo_img}'
            f"<span>{escaped_site}</span></a>"
            '<span class="at-sep">/</span>'
            f'<a class="at-link" href="{escaped_doc_path}">'
            "&larr; Back to Schema</a>"
            "</div>"
            '<div class="at-right">'
            f'<a class="at-btn" href="{escaped_spec_url}">OpenAPI JSON</a>'
            f"{registry_link}"
            "</div>"
            "</header>"
        )

    opts_json = json.dumps(scalar_opts, ensure_ascii=False)
    return (
        "<!doctype html>"
        '<html lang="en"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escaped_title}</title>"
        f"{favicon_tag}"
        f"<style>html,body{{margin:0;padding:0;background:#ffffff;}}"
        f"{header_css}</style>"
        "</head><body>"
        f"{header_html}"
        '<div id="scalar-app"></div>'
        '<script src="/assets/scalar.js"></script>'
        f"<script>Scalar.createApiReference('#scalar-app',{opts_json});"
        "</script>"
        "</body></html>"
    )


def build_one_config(
    config: Config,
    groups: dict[str, GroupMetadata],
) -> dict[str, Any]:
    """Builds the ``one.json`` configuration document for Sourcemeta One.

    Args:
        config: Runtime configuration.
        groups: Non-empty collections discovered from Apicurio Registry.

    Returns:
        Dictionary serializable as ``one.json``.
    """
    html_cfg: dict[str, Any] = {
        "name": config.site_name,
        "description": config.site_description,
    }
    head_html = build_html_head(config)
    if head_html:
        html_cfg["head"] = head_html
    if config.action_title and config.action_url:
        html_cfg["action"] = {
            "title": config.action_title,
            "icon": config.action_icon or "box-seam",
            "url": config.action_url,
        }

    contents: dict[str, Any] = {}
    for gid in sorted(groups):
        meta = groups[gid]
        title = (
            gid.upper()
            if len(gid) <= 4
            else gid.replace("-", " ").title()
        )
        entry: dict[str, Any] = {
            "title": title,
            "path": f"./schemas/{gid}",
            "baseUri": f"{config.public_url}/{gid}",
            "defaultDialect": config.default_dialect,
        }
        if meta.description:
            entry["description"] = meta.description
        contents[gid] = entry

    return {
        "url": config.public_url,
        "html": html_cfg,
        "contents": contents,
    }


def compute_snapshot_hash(
    one_cfg: dict[str, Any], docs: list[SchemaDocument]
) -> str:
    """Computes a deterministic SHA-256 digest of configuration and schemas.

    Args:
        one_cfg: Generated ``one.json`` dictionary.
        docs: Discovered schema documents.

    Returns:
        Hex-encoded SHA-256 digest.
    """
    hasher = hashlib.sha256()
    hasher.update(
        json.dumps(one_cfg, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    )
    for doc in sorted(docs, key=lambda d: (d.group_id, d.relative_path)):
        hasher.update(b"\0")
        hasher.update(f"{doc.group_id}/{doc.relative_path}".encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(doc.content)
    return hasher.hexdigest()


def materialize_workspace(
    stage_dir: Path,
    one_cfg: dict[str, Any],
    docs: list[SchemaDocument],
) -> Path:
    """Writes ``one.json`` and schema files into a clean staging directory.

    Args:
        stage_dir: Directory recreated on each build.
        one_cfg: Generated ``one.json`` dictionary.
        docs: Schema documents to write under ``schemas/<group>/``.

    Returns:
        Path to the written ``one.json`` file.
    """
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)
    for doc in docs:
        target = stage_dir / "schemas" / doc.group_id / doc.relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(doc.content)
    one_json_path = stage_dir / "one.json"
    one_json_path.write_text(
        json.dumps(one_cfg, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return one_json_path


class ServerSupervisor:
    """Manages double-buffered index slots and ``sourcemeta-one-server``."""

    def __init__(
        self, config: Config, state: SyncState, logger: logging.Logger
    ) -> None:
        """Initializes the supervisor.

        Args:
            config: Runtime configuration.
            state: Shared observability state.
            logger: Structured logger instance.
        """
        self.config = config
        self.state = state
        self.logger = logger
        self._proc: subprocess.Popen[bytes] | None = None
        self._proc_lock = threading.Lock()
        self._slots = ("slot-a", "slot-b")
        self._slot_index = 0

    def next_slot_dir(self) -> tuple[str, Path]:
        """Allocates the inactive output slot directory for the next build."""
        name = self._slots[self._slot_index % len(self._slots)]
        self._slot_index += 1
        return name, self.config.work_dir / "output" / name

    def run_index(self, one_json_path: Path, out_dir: Path) -> float:
        """Runs ``sourcemeta-one-index`` into ``out_dir``.

        Args:
            one_json_path: Path to staged ``one.json``.
            out_dir: Empty output directory for the compiled index.

        Returns:
            Indexing duration in seconds.

        Raises:
            RuntimeError: If the indexer exits with a non-zero status code.
        """
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        proc = subprocess.run(
            [self.config.index_bin, str(one_json_path), str(out_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        duration = time.monotonic() - started
        if proc.returncode != 0:
            shutil.rmtree(out_dir, ignore_errors=True)
            output = (proc.stderr or proc.stdout).strip()[:1000]
            raise RuntimeError(
                f"sourcemeta-one-index failed (rc={proc.returncode}): {output}"
            )
        return duration

    def _stop_locked(self) -> None:
        if self._proc is None:
            return
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=3.0)
        self._proc = None

    def _start_locked(self, slot_name: str, out_dir: Path) -> None:
        cmd = [
            self.config.server_bin,
            str(out_dir),
            str(self.config.server_port),
        ]
        self._proc = subprocess.Popen(cmd)
        with self.state.lock:
            self.state.server_pid = self._proc.pid
            self.state.active_slot = slot_name
        log_event(
            self.logger,
            logging.INFO,
            "server_started",
            pid=self._proc.pid,
            slot=slot_name,
            port=self.config.server_port,
        )

    def switch_to(self, slot_name: str, out_dir: Path) -> None:
        """Stops the previous server, starts the new slot, and cleans the old."""
        with self._proc_lock:
            old_slot = self.state.active_slot
            self._stop_locked()
            self._start_locked(slot_name, out_dir)
            if old_slot and old_slot != slot_name:
                old_dir = self.config.work_dir / "output" / old_slot
                if old_dir.exists():
                    shutil.rmtree(old_dir, ignore_errors=True)

    def ensure_running(self) -> None:
        """Restarts ``sourcemeta-one-server`` if it exited unexpectedly."""
        with self._proc_lock:
            if self._proc is None:
                return
            rc = self._proc.poll()
            if rc is None:
                return
            slot_name = self.state.active_slot
            out_dir = self.config.work_dir / "output" / slot_name
            log_event(
                self.logger,
                logging.ERROR,
                "server_exited_unexpectedly_restarting",
                exit_code=rc,
                slot=slot_name,
            )
            with self.state.lock:
                self.state.server_restarts_total += 1
            if out_dir.exists():
                self._start_locked(slot_name, out_dir)

    def is_healthy(self) -> bool:
        """Checks whether the child server process responds 200 on healthz."""
        with self._proc_lock:
            if self._proc is None or self._proc.poll() is not None:
                return False
        url = f"http://127.0.0.1:{self.config.server_port}/self/v1/health"
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                return resp.status == 200
        except Exception:  # noqa: BLE001
            return False

    def stop(self) -> None:
        """Stops the supervised server process cleanly."""
        with self._proc_lock:
            self._stop_locked()
            with self.state.lock:
                self.state.server_pid = None


class SyncController:
    """Coordinates periodic and on-demand Apicurio-to-Sourcemeta-One syncs."""

    def __init__(
        self,
        config: Config,
        client: ApicurioClient,
        supervisor: ServerSupervisor,
        state: SyncState,
        logger: logging.Logger,
    ) -> None:
        """Initializes the sync controller."""
        self.config = config
        self.client = client
        self.supervisor = supervisor
        self.state = state
        self.logger = logger
        self._sync_lock = threading.Lock()
        self.wakeup = threading.Event()
        self.shutdown_event = threading.Event()

    def sync_once(self, force: bool = False) -> bool:
        """Runs a single discovery, diff, index, and reload cycle.

        Args:
            force: If True, rebuilds and reloads even when the snapshot hash
                is unchanged.

        Returns:
            True if a new index was built and activated, False otherwise.
        """
        with self._sync_lock:
            now = time.time()
            with self.state.lock:
                self.state.sync_runs_total += 1
                self.state.last_sync_at = now
                previous_hash = self.state.snapshot_sha256

            try:
                groups, docs = discover_public_schemas(
                    self.client, self.config, self.logger
                )
                one_cfg = build_one_config(self.config, groups)
                new_hash = compute_snapshot_hash(one_cfg, docs)

                if (
                    not force
                    and new_hash == previous_hash
                    and self.supervisor.is_healthy()
                ):
                    with self.state.lock:
                        self.state.last_success_at = time.time()
                        self.state.last_error = None
                    log_event(
                        self.logger,
                        logging.DEBUG,
                        "sync_no_changes",
                        sha256=new_hash[:12],
                        schemas=len(docs),
                    )
                    return False

                stage_dir = self.config.work_dir / "stage"
                one_json_path = materialize_workspace(stage_dir, one_cfg, docs)
                slot_name, out_dir = self.supervisor.next_slot_dir()
                duration = self.supervisor.run_index(one_json_path, out_dir)
                self.supervisor.switch_to(slot_name, out_dir)

                schema_paths = [f"{d.group_id}/{d.relative_path}" for d in docs]
                catalog_entries = build_catalog_entries(
                    self.config.public_url, docs
                )
                with self.state.lock:
                    self.state.snapshot_sha256 = new_hash
                    self.state.collections = sorted(groups)
                    self.state.schemas = schema_paths
                    self.state.catalog_entries = catalog_entries
                    self.state.last_index_duration_seconds = duration
                    self.state.last_success_at = time.time()
                    self.state.last_error = None
                    self.state.reloads_total += 1

                log_event(
                    self.logger,
                    logging.INFO,
                    "sync_indexed_and_reloaded",
                    sha256=new_hash[:12],
                    collections=sorted(groups),
                    schemas_count=len(docs),
                    schemas=schema_paths,
                    index_ms=round(duration * 1000, 1),
                    slot=slot_name,
                )
                return True
            except Exception as exc:  # noqa: BLE001
                with self.state.lock:
                    self.state.sync_errors_total += 1
                    self.state.last_error = str(exc)
                log_event(
                    self.logger,
                    logging.ERROR,
                    "sync_failed_keeping_previous_index",
                    error=str(exc),
                )
                return False


def build_catalog_entries(
    public_url: str, docs: list[SchemaDocument]
) -> list[dict[str, str]]:
    """Builds clean public catalog descriptors for ``GET /catalog``.

    Args:
        public_url: Public origin URL (without trailing slash).
        docs: Normalized schema documents currently indexed.

    Returns:
        Sorted list of JSON-serializable catalog entries.
    """
    entries: list[dict[str, str]] = []
    for doc in sorted(docs, key=lambda d: (d.group_id, d.relative_path)):
        if doc.branch == "latest":
            portal_path = f"/{doc.group_id}/{doc.artifact_id}"
        else:
            portal_path = f"/{doc.group_id}/{doc.branch}/{doc.artifact_id}"
        entry: dict[str, str] = {
            "collection": doc.group_id,
            "artifact": doc.artifact_id,
            "branch": doc.branch,
            "artifactType": doc.artifact_type,
            "path": portal_path,
            "portalUrl": f"{public_url}{portal_path}",
            "schemaUrl": f"{public_url}/{doc.group_id}/{doc.relative_path}",
            "bundleUrl": f"{public_url}{portal_path}.json?bundle=1",
        }
        if doc.artifact_type == "OPENAPI":
            entry["docsUrl"] = f"{public_url}/docs{portal_path}"
        entries.append(entry)
    return entries


def filter_search_results(
    entries: list[dict[str, Any]], limit: int
) -> list[dict[str, Any]]:
    """Removes internal ``/self/`` schemas and trims results to ``limit``.

    Args:
        entries: Raw search results returned by Sourcemeta One.
        limit: Maximum number of results to return.

    Returns:
        Filtered list containing only non-internal schema entries.
    """
    filtered = [
        item
        for item in entries
        if isinstance(item, dict)
        and not str(item.get("path", "")).startswith("/self/")
    ]
    return filtered[:limit]


def proxy_filtered_search(
    server_port: int, query_string: str, timeout: float = 5.0
) -> tuple[int, str, bytes]:
    """Proxies ``/self/v1/api/search`` while stripping internal ``/self/`` hits.

    Requests ``limit=100`` from the local Sourcemeta One server so internal
    ``/self/`` schemas never crowd out corporate results, then filters out
    ``/self/*`` entries and slices back to the caller's requested limit.

    Args:
        server_port: Local port where ``sourcemeta-one-server`` listens.
        query_string: Raw URL query string (without leading ``?``).
        timeout: HTTP timeout in seconds.

    Returns:
        Tuple of ``(status_code, content_type, response_body_bytes)``.
    """
    params = urllib.parse.parse_qs(query_string, keep_blank_values=True)
    requested_limit = 10
    upstream_params: list[tuple[str, str]] = []
    valid_limit = True
    for key, values in params.items():
        if key == "limit" and len(values) == 1:
            try:
                parsed_limit = int(values[0])
            except ValueError:
                valid_limit = False
                upstream_params.append((key, values[0]))
                continue
            if 1 <= parsed_limit <= 100:
                requested_limit = parsed_limit
            else:
                valid_limit = False
                upstream_params.append((key, values[0]))
        else:
            for val in values:
                upstream_params.append((key, val))

    if valid_limit:
        upstream_params.append(("limit", "100"))

    encoded = urllib.parse.urlencode(upstream_params)
    url = f"http://127.0.0.1:{server_port}/self/v1/api/search"
    if encoded:
        url = f"{url}?{encoded}"

    req = urllib.request.Request(
        url, headers={"Accept": "application/json"}, method="GET"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "application/json")
            status = resp.status
    except urllib.error.HTTPError as exc:
        return (
            exc.code,
            exc.headers.get("Content-Type", "application/problem+json"),
            exc.read(),
        )
    except Exception as exc:  # noqa: BLE001
        err_body = json.dumps(
            {"title": "Search Unavailable", "status": 502, "detail": str(exc)}
        ).encode("utf-8")
        return 502, "application/problem+json", err_body

    if status != 200:
        return status, ctype, raw

    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, ctype, raw

    if isinstance(parsed, list):
        cleaned = filter_search_results(parsed, requested_limit)
        return (
            200,
            "application/json",
            json.dumps(cleaned, ensure_ascii=False).encode("utf-8"),
        )
    return status, ctype, raw


def format_metrics(state: SyncState, server_up: bool) -> str:
    """Renders Prometheus exposition metrics from ``SyncState``.

    Args:
        state: Shared sync state.
        server_up: Current health status of ``sourcemeta-one-server``.

    Returns:
        Prometheus text format 0.0.4 payload.
    """
    with state.lock:
        lines = [
            "# HELP apicurio_one_sync_schemas Schemas indexed in Sourcemeta One.",
            "# TYPE apicurio_one_sync_schemas gauge",
            f"apicurio_one_sync_schemas {len(state.schemas)}",
            "# HELP apicurio_one_sync_collections Collections indexed in Sourcemeta One.",
            "# TYPE apicurio_one_sync_collections gauge",
            f"apicurio_one_sync_collections {len(state.collections)}",
            "# HELP apicurio_one_sync_runs_total Total sync loop executions.",
            "# TYPE apicurio_one_sync_runs_total counter",
            f"apicurio_one_sync_runs_total {state.sync_runs_total}",
            "# HELP apicurio_one_sync_errors_total Total failed sync attempts.",
            "# TYPE apicurio_one_sync_errors_total counter",
            f"apicurio_one_sync_errors_total {state.sync_errors_total}",
            "# HELP apicurio_one_sync_reloads_total Total index rebuilds and reloads.",
            "# TYPE apicurio_one_sync_reloads_total counter",
            f"apicurio_one_sync_reloads_total {state.reloads_total}",
            "# HELP apicurio_one_sync_server_restarts_total Unexpected restarts.",
            "# TYPE apicurio_one_sync_server_restarts_total counter",
            f"apicurio_one_sync_server_restarts_total {state.server_restarts_total}",
            "# HELP apicurio_one_sync_last_index_duration_seconds Last index duration.",
            "# TYPE apicurio_one_sync_last_index_duration_seconds gauge",
            "apicurio_one_sync_last_index_duration_seconds "
            f"{state.last_index_duration_seconds:.6f}",
            "# HELP apicurio_one_sync_last_success_timestamp_seconds Last success unix time.",
            "# TYPE apicurio_one_sync_last_success_timestamp_seconds gauge",
            "apicurio_one_sync_last_success_timestamp_seconds "
            f"{state.last_success_at or 0:.3f}",
            "# HELP apicurio_one_sync_server_up Whether server health check passes.",
            "# TYPE apicurio_one_sync_server_up gauge",
            f"apicurio_one_sync_server_up {1 if server_up else 0}",
        ]
    return "\n".join(lines) + "\n"


def make_admin_server(controller: SyncController) -> ThreadingHTTPServer:
    """Creates the threaded admin HTTP server for health, status, and metrics.

    Args:
        controller: Active ``SyncController`` instance.

    Returns:
        Bound ``ThreadingHTTPServer`` ready for ``serve_forever()``.
    """

    scalar_bundle_cache: bytes | None = None
    scalar_bundle_lock = threading.Lock()

    def _load_scalar_bundle() -> bytes | None:
        nonlocal scalar_bundle_cache
        with scalar_bundle_lock:
            if scalar_bundle_cache is None:
                path = controller.config.scalar_bundle_path
                if path.is_file():
                    scalar_bundle_cache = path.read_bytes()
            return scalar_bundle_cache

    class AdminHandler(BaseHTTPRequestHandler):
        """HTTP handler for ``/healthz``, ``/readyz``, ``/status``, ``/metrics``."""

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(
            self,
            status: int,
            content_type: str,
            body: bytes,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if extra_headers:
                for header_name, header_val in extra_headers.items():
                    self.send_header(header_name, header_val)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            if path == "/healthz":
                self._send(200, "application/json", b'{"status":"ok"}\n')
                return
            if path == "/readyz":
                ready = controller.supervisor.is_healthy()
                code = 200 if ready else 503
                body = (
                    json.dumps(
                        {"status": "ready" if ready else "not_ready"}
                    ).encode("utf-8")
                    + b"\n"
                )
                self._send(code, "application/json", body)
                return
            if path == "/assets/scalar.js":
                bundle = _load_scalar_bundle()
                if bundle is None:
                    self._send(
                        404,
                        "application/json",
                        b'{"error":"scalar_bundle_missing"}\n',
                    )
                    return
                self._send(
                    200,
                    "application/javascript; charset=utf-8",
                    bundle,
                    extra_headers={"Cache-Control": "public, max-age=86400"},
                )
                return
            if path.startswith("/docs/"):
                if not controller.config.scalar_enabled:
                    self._send(
                        404,
                        "application/json",
                        b'{"error":"scalar_disabled"}\n',
                    )
                    return
                doc_path = "/" + path[len("/docs/") :].strip("/")
                if not is_valid_doc_path(doc_path):
                    self._send(
                        400,
                        "application/json",
                        b'{"error":"invalid_doc_path"}\n',
                    )
                    return
                with controller.state.lock:
                    known_paths = {
                        e["path"]
                        for e in controller.state.catalog_entries
                        if e.get("artifactType") == "OPENAPI"
                    }
                if doc_path not in known_paths:
                    self._send(
                        404,
                        "application/json",
                        b'{"error":"openapi_not_found"}\n',
                    )
                    return
                params = urllib.parse.parse_qs(parsed.query)
                embedded = params.get("embed", [""])[0] in ("1", "true")
                page = render_scalar_docs_html(
                    controller.config, doc_path, embedded=embedded
                ).encode("utf-8")
                self._send(
                    200,
                    "text/html; charset=utf-8",
                    page,
                    extra_headers={"Cache-Control": "public, max-age=60"},
                )
                return
            if path == "/search-proxy":
                status, ctype, body = proxy_filtered_search(
                    controller.config.server_port, parsed.query
                )
                self._send(
                    status,
                    ctype,
                    body,
                    extra_headers={"Access-Control-Allow-Origin": "*"},
                )
                return
            if path == "/catalog":
                with controller.state.lock:
                    payload = {
                        "publicUrl": controller.config.public_url,
                        "snapshotSha256": controller.state.snapshot_sha256,
                        "collections": list(controller.state.collections),
                        "schemas": list(controller.state.catalog_entries),
                    }
                self._send(
                    200,
                    "application/json",
                    (json.dumps(payload, indent=2) + "\n").encode("utf-8"),
                    extra_headers={
                        "Access-Control-Allow-Origin": "*",
                        "Cache-Control": "public, max-age=30",
                    },
                )
                return
            if path == "/status":
                server_up = controller.supervisor.is_healthy()
                with controller.state.lock:
                    payload = {
                        "serverUp": server_up,
                        "serverPid": controller.state.server_pid,
                        "activeSlot": controller.state.active_slot,
                        "snapshotSha256": controller.state.snapshot_sha256,
                        "publicLabels": [
                            str(s) for s in controller.config.public_labels
                        ],
                        "collections": controller.state.collections,
                        "schemas": controller.state.schemas,
                        "syncRunsTotal": controller.state.sync_runs_total,
                        "syncErrorsTotal": controller.state.sync_errors_total,
                        "reloadsTotal": controller.state.reloads_total,
                        "serverRestartsTotal": (
                            controller.state.server_restarts_total
                        ),
                        "lastIndexDurationMs": round(
                            controller.state.last_index_duration_seconds * 1000,
                            1,
                        ),
                        "lastSyncAt": controller.state.last_sync_at,
                        "lastSuccessAt": controller.state.last_success_at,
                        "lastError": controller.state.last_error,
                        "uptimeSeconds": round(
                            time.time() - controller.state.started_at, 1
                        ),
                    }
                self._send(
                    200,
                    "application/json",
                    (json.dumps(payload, indent=2) + "\n").encode("utf-8"),
                )
                return
            if path == "/metrics":
                body = format_metrics(
                    controller.state, controller.supervisor.is_healthy()
                ).encode("utf-8")
                self._send(
                    200, "text/plain; version=0.0.4; charset=utf-8", body
                )
                return
            self._send(404, "application/json", b'{"error":"not_found"}\n')

        def do_POST(self) -> None:  # noqa: N802
            path = urllib.parse.urlsplit(self.path).path
            if path == "/reload":
                controller.wakeup.set()
                log_event(
                    controller.logger, logging.INFO, "manual_reload_requested"
                )
                self._send(
                    202, "application/json", b'{"status":"sync_triggered"}\n'
                )
                return
            self._send(404, "application/json", b'{"error":"not_found"}\n')

    return ThreadingHTTPServer(
        ("0.0.0.0", controller.config.admin_port), AdminHandler
    )


def main() -> int:
    """Process entrypoint for ``apicurio-one-sync``."""
    config = Config.from_env()
    logger = setup_logging(config.log_level)
    state = SyncState()
    client = ApicurioClient(config, logger)
    supervisor = ServerSupervisor(config, state, logger)
    controller = SyncController(config, client, supervisor, state, logger)

    def _handle_signal(signum: int, _frame: Any) -> None:
        log_event(
            logger,
            logging.INFO,
            "signal_received_shutting_down",
            signal=signum,
        )
        controller.shutdown_event.set()
        controller.wakeup.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    admin_server = make_admin_server(controller)
    admin_thread = threading.Thread(
        target=admin_server.serve_forever, daemon=True
    )
    admin_thread.start()

    log_event(
        logger,
        logging.INFO,
        "starting_apicurio_one_sync",
        apicurio_url=config.apicurio_url,
        public_url=config.public_url,
        public_labels=[str(s) for s in config.public_labels],
        public_groups=list(config.public_groups),
        sync_interval_seconds=config.sync_interval_seconds,
        server_port=config.server_port,
        admin_port=config.admin_port,
    )

    def _watchdog() -> None:
        while not controller.shutdown_event.wait(2.0):
            supervisor.ensure_running()

    watchdog_thread = threading.Thread(target=_watchdog, daemon=True)
    watchdog_thread.start()

    try:
        controller.sync_once(force=True)
        while not controller.shutdown_event.is_set():
            controller.wakeup.wait(timeout=config.sync_interval_seconds)
            controller.wakeup.clear()
            if controller.shutdown_event.is_set():
                break
            controller.sync_once(force=False)
    finally:
        admin_server.shutdown()
        admin_server.server_close()
        supervisor.stop()
        log_event(logger, logging.INFO, "shutdown_complete")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
