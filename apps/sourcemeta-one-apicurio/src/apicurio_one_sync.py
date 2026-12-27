#!/usr/bin/env python3
"""Sync public schemas from Apicurio Registry v3 into Sourcemeta One."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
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
    logger = logging.getLogger("apicurio-one-sync")
    logger.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    return logger


def log_event(logger: logging.Logger, level: int, msg: str, **fields: Any) -> None:
    logger.log(level, msg, extra={"extra_fields": fields})


def _parse_csv(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Config:
    apicurio_url: str
    public_url: str
    apicurio_api_key: str = ""
    apicurio_auth_header: str = "X-Api-Key"
    apicurio_auth_scheme: str = ""
    public_groups: tuple[str, ...] = ("aios", "metis")
    visibility_label_key: str = "visibility"
    visibility_label_value: str = "public"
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

        return cls(
            apicurio_url=apicurio_url,
            public_url=public_url,
            apicurio_api_key=api_key,
            apicurio_auth_header=os.environ.get("APICURIO_AUTH_HEADER", "X-Api-Key").strip(),
            apicurio_auth_scheme=os.environ.get("APICURIO_AUTH_SCHEME", "").strip(),
            public_groups=_parse_csv(os.environ.get("PUBLIC_GROUPS", "aios,metis")),
            visibility_label_key=os.environ.get("VISIBILITY_LABEL_KEY", "visibility").strip(),
            visibility_label_value=os.environ.get("VISIBILITY_LABEL_VALUE", "public").strip(),
            excluded_artifacts=_parse_csv(os.environ.get("EXCLUDED_ARTIFACTS", "index")),
            artifact_types=tuple(
                t.upper() for t in _parse_csv(os.environ.get("ARTIFACT_TYPES", "JSON,OPENAPI"))
            ),
            branch_pattern=os.environ.get("BRANCH_PATTERN", r"^v[0-9]+$").strip(),
            default_dialect=os.environ.get(
                "DEFAULT_DIALECT", "https://json-schema.org/draft/2020-12/schema"
            ).strip(),
            site_name=os.environ.get("SITE_NAME", "AstraTeam Public").strip(),
            site_description=os.environ.get(
                "SITE_DESCRIPTION", "Public JSON Schema catalog"
            ).strip(),
            action_title=os.environ.get("ACTION_TITLE", "").strip(),
            action_icon=os.environ.get("ACTION_ICON", "box-seam").strip(),
            action_url=os.environ.get("ACTION_URL", "").strip(),
            hide_vendor_footer=os.environ.get("HIDE_VENDOR_FOOTER", "true").strip().lower()
            in ("1", "true", "yes"),
            hide_self_directory=os.environ.get("HIDE_SELF_DIRECTORY", "false").strip().lower()
            in ("1", "true", "yes"),
            footer_text=os.environ.get("FOOTER_TEXT", "").strip(),
            footer_link_title=os.environ.get("FOOTER_LINK_TITLE", "").strip(),
            footer_link_url=os.environ.get("FOOTER_LINK_URL", "").strip(),
            brand_logo_svg_data_uri=os.environ.get("BRAND_LOGO_DATA_URI", "").strip(),
            favicon_data_uri=os.environ.get("FAVICON_DATA_URI", "").strip(),
            html_head_extra=os.environ.get("HTML_HEAD", "").strip(),
            sync_interval_seconds=float(os.environ.get("SYNC_INTERVAL_SECONDS", "15")),
            http_timeout_seconds=float(os.environ.get("HTTP_TIMEOUT_SECONDS", "15")),
            http_retries=int(os.environ.get("HTTP_RETRIES", "3")),
            server_port=int(os.environ.get("SOURCEMETA_ONE_PORT", "8000")),
            admin_port=int(os.environ.get("ADMIN_PORT", "8081")),
            work_dir=Path(os.environ.get("WORK_DIR", "/tmp/sourcemeta-sync")),
            index_bin=os.environ.get("INDEX_BIN", "/usr/bin/sourcemeta-one-index"),
            server_bin=os.environ.get("SERVER_BIN", "/usr/bin/sourcemeta-one-server"),
            log_level=os.environ.get("LOG_LEVEL", "INFO"),
        )


@dataclass(frozen=True)
class SchemaDocument:
    group_id: str
    artifact_id: str
    branch: str
    artifact_type: str
    relative_path: str
    content: bytes


@dataclass(frozen=True)
class GroupMetadata:
    group_id: str
    description: str = ""
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class SyncState:
    started_at: float = field(default_factory=time.time)
    last_sync_at: float | None = None
    last_success_at: float | None = None
    last_error: str | None = None
    last_index_duration_seconds: float = 0.0
    snapshot_sha256: str = ""
    collections: list[str] = field(default_factory=list)
    schemas: list[str] = field(default_factory=list)
    sync_runs_total: int = 0
    sync_errors_total: int = 0
    reloads_total: int = 0
    server_restarts_total: int = 0
    server_pid: int | None = None
    active_slot: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class ApicurioClient:
    def __init__(self, config: Config, logger: logging.Logger) -> None:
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
                with urllib.request.urlopen(req, timeout=self.config.http_timeout_seconds) as resp:
                    return resp.read()
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")[:300]
                if exc.code in (401, 403, 404):
                    raise RuntimeError(f"GET {path} -> HTTP {exc.code}: {body}") from exc
                last_err = RuntimeError(f"GET {path} -> HTTP {exc.code}: {body}")
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            if attempt < self.config.http_retries:
                time.sleep(min(2.0 ** (attempt - 1), 4.0))
        raise RuntimeError(f"GET {path} failed after {self.config.http_retries} tries: {last_err}")

    def _get_json(self, path: str) -> dict[str, Any]:
        raw = self._get_bytes(path, accept="application/json")
        return json.loads(raw.decode("utf-8"))

    def _paginate(self, path: str, items_key: str, extra_params: str = "") -> list[dict[str, Any]]:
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
        encoded = urllib.parse.quote(group_id, safe="")
        return self._paginate(f"/groups/{encoded}/artifacts", "artifacts")

    def search_artifacts_by_label(self, key: str, value: str) -> list[dict[str, Any]]:
        label_param = urllib.parse.quote(f"{key}:{value}", safe=":")
        return self._paginate("/search/artifacts", "artifacts", extra_params=f"labels={label_param}")

    def list_branches(self, group_id: str, artifact_id: str) -> list[str]:
        g_enc = urllib.parse.quote(group_id, safe="")
        a_enc = urllib.parse.quote(artifact_id, safe="")
        items = self._paginate(f"/groups/{g_enc}/artifacts/{a_enc}/branches", "branches")
        return [str(b["branchId"]) for b in items if b.get("branchId")]

    def fetch_branch_content(self, group_id: str, artifact_id: str, branch: str) -> bytes:
        g_enc = urllib.parse.quote(group_id, safe="")
        a_enc = urllib.parse.quote(artifact_id, safe="")
        b_enc = urllib.parse.quote(f"branch={branch}", safe="=")
        return self._get_bytes(
            f"/groups/{g_enc}/artifacts/{a_enc}/versions/{b_enc}/content",
            accept="application/json, */*",
        )


def normalize_schema_content(
    raw: bytes,
    public_url: str,
    group_id: str,
    relative_path: str,
    artifact_type: str,
    logger: logging.Logger,
) -> bytes | None:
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
        if isinstance(current_id, str) and not current_id.startswith(expected_prefix):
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
            return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    return raw


def discover_public_schemas(
    client: ApicurioClient,
    config: Config,
    logger: logging.Logger,
) -> tuple[dict[str, GroupMetadata], list[SchemaDocument]]:
    branch_re = re.compile(config.branch_pattern)
    excluded = set(config.excluded_artifacts)
    allowed_types = set(config.artifact_types)

    groups_meta: dict[str, GroupMetadata] = {}
    public_group_ids: set[str] = set(config.public_groups)

    try:
        for grp in client.list_groups():
            groups_meta[grp.group_id] = grp
            if (
                config.visibility_label_key
                and grp.labels.get(config.visibility_label_key) == config.visibility_label_value
            ):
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

    # Key: (group_id, artifact_id) -> artifact_type
    targets: dict[tuple[str, str], str] = {}

    for gid in sorted(public_group_ids):
        if gid not in groups_meta:
            groups_meta[gid] = client.get_group(gid) or GroupMetadata(group_id=gid)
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

    if config.visibility_label_key and config.visibility_label_value:
        try:
            labeled = client.search_artifacts_by_label(
                config.visibility_label_key, config.visibility_label_value
            )
            for art in labeled:
                gid = str(art.get("groupId") or "")
                aid = str(art.get("artifactId") or "")
                atype = str(art.get("artifactType") or "").upper()
                if not gid or gid == "default" or not aid or aid in excluded:
                    continue
                if atype not in allowed_types:
                    continue
                if gid not in groups_meta:
                    groups_meta[gid] = client.get_group(gid) or GroupMetadata(group_id=gid)
                targets[(gid, aid)] = atype
        except RuntimeError as exc:
            log_event(
                logger,
                logging.WARNING,
                "search_labeled_artifacts_failed",
                label=f"{config.visibility_label_key}:{config.visibility_label_value}",
                error=str(exc),
            )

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
            rel_path = f"{aid}{ext}" if branch == "latest" else f"{branch}/{aid}{ext}"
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

    used_groups = {d.group_id: groups_meta.get(d.group_id, GroupMetadata(d.group_id)) for d in docs}
    return used_groups, docs


def build_html_head(config: Config) -> str:
    css_rules: list[str] = []
    js_lines: list[str] = []

    if config.hide_vendor_footer:
        css_rules.append("footer > * { display: none !important; }")
        css_rules.append("footer .custom-brand-footer { display: flex !important; width: 100%; justify-content: space-between; align-items: center; gap: 1rem; flex-wrap: wrap; }")
        footer_left = config.footer_text or f"{config.site_name} Schemas"
        footer_link_title = config.footer_link_title
        footer_link_url = config.footer_link_url
        js_lines.append(
            "document.addEventListener('DOMContentLoaded',function(){"
            "var f=document.querySelector('footer');if(!f)return;"
            "f.innerHTML='';"
            "var wrap=document.createElement('div');wrap.className='custom-brand-footer';"
            "var l=document.createElement('small');l.className='text-secondary';"
            f"l.textContent={json.dumps(footer_left)};wrap.appendChild(l);"
            + (
                "var r=document.createElement('small');"
                "var a=document.createElement('a');a.className='text-secondary text-decoration-none';"
                f"a.href={json.dumps(footer_link_url)};a.textContent={json.dumps(footer_link_title)};"
                "r.appendChild(a);wrap.appendChild(r);"
                if footer_link_title and footer_link_url
                else ""
            )
            + "f.appendChild(wrap);});"
        )

    if config.brand_logo_svg_data_uri:
        safe_uri = config.brand_logo_svg_data_uri.replace("'", "%27")
        css_rules.append(
            "a.navbar-brand::before {"
            "content: ''; display: inline-block; width: 22px; height: 22px; margin-right: 10px;"
            f"background: url('{safe_uri}') center/contain no-repeat; flex-shrink: 0; }}"
        )

    if config.favicon_data_uri:
        js_lines.append(
            "(function(){"
            "document.querySelectorAll(\"link[rel*='icon']\").forEach(function(el){el.remove();});"
            "var l=document.createElement('link');l.rel='icon';l.type='image/svg+xml';"
            f"l.href={json.dumps(config.favicon_data_uri)};document.head.appendChild(l);"
            "})();"
        )

    if config.hide_self_directory:
        js_lines.append(
            "document.addEventListener('DOMContentLoaded',function(){"
            "document.querySelectorAll('h2,h3,h4,h5,h6,p,div').forEach(function(el){"
            "if(el.children.length===0 && el.textContent && el.textContent.trim()==='Special directories'){"
            "var tbl=el.nextElementSibling;if(tbl)tbl.style.display='none';el.style.display='none';"
            "}});});"
        )

    parts: list[str] = []
    if css_rules:
        parts.append(f"<style>{''.join(css_rules)}</style>")
    if js_lines:
        parts.append(f"<script>{''.join(js_lines)}</script>")
    if config.html_head_extra:
        parts.append(config.html_head_extra)
    return "".join(parts)


def build_one_config(
    config: Config,
    groups: dict[str, GroupMetadata],
) -> dict[str, Any]:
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
        entry: dict[str, Any] = {
            "title": gid.upper() if len(gid) <= 4 else gid.replace("-", " ").title(),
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


def compute_snapshot_hash(one_cfg: dict[str, Any], docs: list[SchemaDocument]) -> str:
    hasher = hashlib.sha256()
    hasher.update(json.dumps(one_cfg, sort_keys=True, separators=(",", ":")).encode("utf-8"))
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
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)
    for doc in docs:
        target = stage_dir / "schemas" / doc.group_id / doc.relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(doc.content)
    one_json_path = stage_dir / "one.json"
    one_json_path.write_text(
        json.dumps(one_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return one_json_path


class ServerSupervisor:
    def __init__(self, config: Config, state: SyncState, logger: logging.Logger) -> None:
        self.config = config
        self.state = state
        self.logger = logger
        self._proc: subprocess.Popen[bytes] | None = None
        self._proc_lock = threading.Lock()
        self._slots = ("slot-a", "slot-b")
        self._slot_index = 0

    def next_slot_dir(self) -> tuple[str, Path]:
        name = self._slots[self._slot_index % len(self._slots)]
        self._slot_index += 1
        return name, self.config.work_dir / "output" / name

    def run_index(self, one_json_path: Path, out_dir: Path) -> float:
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
            raise RuntimeError(
                f"sourcemeta-one-index failed (rc={proc.returncode}): "
                f"{(proc.stderr or proc.stdout).strip()[:1000]}"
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
        cmd = [self.config.server_bin, str(out_dir), str(self.config.server_port)]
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
        with self._proc_lock:
            old_slot = self.state.active_slot
            self._stop_locked()
            self._start_locked(slot_name, out_dir)
            if old_slot and old_slot != slot_name:
                old_dir = self.config.work_dir / "output" / old_slot
                if old_dir.exists():
                    shutil.rmtree(old_dir, ignore_errors=True)

    def ensure_running(self) -> None:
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
        with self._proc_lock:
            self._stop_locked()
            with self.state.lock:
                self.state.server_pid = None


class SyncController:
    def __init__(
        self,
        config: Config,
        client: ApicurioClient,
        supervisor: ServerSupervisor,
        state: SyncState,
        logger: logging.Logger,
    ) -> None:
        self.config = config
        self.client = client
        self.supervisor = supervisor
        self.state = state
        self.logger = logger
        self._sync_lock = threading.Lock()
        self.wakeup = threading.Event()
        self.shutdown_event = threading.Event()

    def sync_once(self, force: bool = False) -> bool:
        with self._sync_lock:
            now = time.time()
            with self.state.lock:
                self.state.sync_runs_total += 1
                self.state.last_sync_at = now
                previous_hash = self.state.snapshot_sha256

            try:
                groups, docs = discover_public_schemas(self.client, self.config, self.logger)
                one_cfg = build_one_config(self.config, groups)
                new_hash = compute_snapshot_hash(one_cfg, docs)

                if not force and new_hash == previous_hash and self.supervisor.is_healthy():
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
                with self.state.lock:
                    self.state.snapshot_sha256 = new_hash
                    self.state.collections = sorted(groups)
                    self.state.schemas = schema_paths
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


def format_metrics(state: SyncState, server_up: bool) -> str:
    with state.lock:
        lines = [
            "# HELP apicurio_one_sync_schemas Number of schemas indexed in Sourcemeta One.",
            "# TYPE apicurio_one_sync_schemas gauge",
            f"apicurio_one_sync_schemas {len(state.schemas)}",
            "# HELP apicurio_one_sync_collections Number of collections indexed in Sourcemeta One.",
            "# TYPE apicurio_one_sync_collections gauge",
            f"apicurio_one_sync_collections {len(state.collections)}",
            "# HELP apicurio_one_sync_runs_total Total sync loop executions.",
            "# TYPE apicurio_one_sync_runs_total counter",
            f"apicurio_one_sync_runs_total {state.sync_runs_total}",
            "# HELP apicurio_one_sync_errors_total Total failed sync attempts.",
            "# TYPE apicurio_one_sync_errors_total counter",
            f"apicurio_one_sync_errors_total {state.sync_errors_total}",
            "# HELP apicurio_one_sync_reloads_total Total index rebuilds and server reloads.",
            "# TYPE apicurio_one_sync_reloads_total counter",
            f"apicurio_one_sync_reloads_total {state.reloads_total}",
            "# HELP apicurio_one_sync_server_restarts_total Unexpected server restarts.",
            "# TYPE apicurio_one_sync_server_restarts_total counter",
            f"apicurio_one_sync_server_restarts_total {state.server_restarts_total}",
            "# HELP apicurio_one_sync_last_index_duration_seconds Last index build duration.",
            "# TYPE apicurio_one_sync_last_index_duration_seconds gauge",
            f"apicurio_one_sync_last_index_duration_seconds {state.last_index_duration_seconds:.6f}",
            "# HELP apicurio_one_sync_last_success_timestamp_seconds Unix timestamp of last success.",
            "# TYPE apicurio_one_sync_last_success_timestamp_seconds gauge",
            f"apicurio_one_sync_last_success_timestamp_seconds {state.last_success_at or 0:.3f}",
            "# HELP apicurio_one_sync_server_up Whether sourcemeta-one-server health check passes.",
            "# TYPE apicurio_one_sync_server_up gauge",
            f"apicurio_one_sync_server_up {1 if server_up else 0}",
        ]
    return "\n".join(lines) + "\n"


def make_admin_server(controller: SyncController) -> ThreadingHTTPServer:
    class AdminHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = urllib.parse.urlsplit(self.path).path
            if path == "/healthz":
                self._send(200, "application/json", b'{"status":"ok"}\n')
                return
            if path == "/readyz":
                ready = controller.supervisor.is_healthy()
                code = 200 if ready else 503
                body = json.dumps({"status": "ready" if ready else "not_ready"}).encode("utf-8") + b"\n"
                self._send(code, "application/json", body)
                return
            if path == "/status":
                server_up = controller.supervisor.is_healthy()
                with controller.state.lock:
                    payload = {
                        "serverUp": server_up,
                        "serverPid": controller.state.server_pid,
                        "activeSlot": controller.state.active_slot,
                        "snapshotSha256": controller.state.snapshot_sha256,
                        "collections": controller.state.collections,
                        "schemas": controller.state.schemas,
                        "syncRunsTotal": controller.state.sync_runs_total,
                        "syncErrorsTotal": controller.state.sync_errors_total,
                        "reloadsTotal": controller.state.reloads_total,
                        "serverRestartsTotal": controller.state.server_restarts_total,
                        "lastIndexDurationMs": round(
                            controller.state.last_index_duration_seconds * 1000, 1
                        ),
                        "lastSyncAt": controller.state.last_sync_at,
                        "lastSuccessAt": controller.state.last_success_at,
                        "lastError": controller.state.last_error,
                        "uptimeSeconds": round(time.time() - controller.state.started_at, 1),
                    }
                self._send(200, "application/json", (json.dumps(payload, indent=2) + "\n").encode("utf-8"))
                return
            if path == "/metrics":
                body = format_metrics(controller.state, controller.supervisor.is_healthy()).encode("utf-8")
                self._send(200, "text/plain; version=0.0.4; charset=utf-8", body)
                return
            self._send(404, "application/json", b'{"error":"not_found"}\n')

        def do_POST(self) -> None:  # noqa: N802
            path = urllib.parse.urlsplit(self.path).path
            if path == "/reload":
                controller.wakeup.set()
                log_event(controller.logger, logging.INFO, "manual_reload_requested")
                self._send(202, "application/json", b'{"status":"sync_triggered"}\n')
                return
            self._send(404, "application/json", b'{"error":"not_found"}\n')

    return ThreadingHTTPServer(("0.0.0.0", controller.config.admin_port), AdminHandler)


def main() -> int:
    config = Config.from_env()
    logger = setup_logging(config.log_level)
    state = SyncState()
    client = ApicurioClient(config, logger)
    supervisor = ServerSupervisor(config, state, logger)
    controller = SyncController(config, client, supervisor, state, logger)

    def _handle_signal(signum: int, _frame: Any) -> None:
        log_event(logger, logging.INFO, "signal_received_shutting_down", signal=signum)
        controller.shutdown_event.set()
        controller.wakeup.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    admin_server = make_admin_server(controller)
    admin_thread = threading.Thread(target=admin_server.serve_forever, daemon=True)
    admin_thread.start()

    log_event(
        logger,
        logging.INFO,
        "starting_apicurio_one_sync",
        apicurio_url=config.apicurio_url,
        public_url=config.public_url,
        public_groups=list(config.public_groups),
        visibility_label=f"{config.visibility_label_key}={config.visibility_label_value}",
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
