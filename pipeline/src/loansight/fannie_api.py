"""Fannie Mae Single-Family Loan Performance data sources.

Two sources share one interface (list_files / fetch):

* FannieMaeApiSource: the Developer Portal API. It gets an OAuth token with the
  client-credentials grant, lists the quarterly files, and asks for a signed
  download link right before each download (links expire in about an hour).
  Endpoint paths are configuration (FANNIE_* in .env), so they can be copied
  from the Developer Portal docs or from notebook 01 without code changes.

* DropFolderSource: a folder you copy zips into by hand (for example files
  downloaded from Data Dynamics). Used when FANNIE_API_BASE is empty, and handy
  for testing the pipeline end to end.

Each listed file carries a `version`. Fannie Mae rewrites every quarterly file
at each release (new performance months are appended), so a new version of an
already-ingested quarter means a new release to ingest.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from loansight import files
from loansight.config import Settings

log = logging.getLogger(__name__)

QUARTER_RE = re.compile(r"(\d{4})\s*Q([1-4])", re.IGNORECASE)
NAME_KEYS = ("fileName", "filename", "file_name", "name", "file", "key", "objectKey")
VERSION_KEYS = (
    "lastModified",
    "lastModifiedDate",
    "last_modified",
    "updatedDate",
    "updated",
    "releaseDate",
    "release",
    "publishedDate",
    "etag",
    "eTag",
    "version",
)
SIZE_KEYS = ("size", "fileSize", "contentLength", "sizeInBytes")
URL_KEYS = (
    "url",
    "signedUrl",
    "signedURL",
    "presignedUrl",
    "downloadUrl",
    "downloadURL",
    "s3Url",
    "s3Uri",
    "s3URI",
    "link",
)

# FANNIE_LIST_PATH / FANNIE_FILE_URL_PATH may contain these placeholders; then the
# source calls one endpoint per target quarter (api.fanniemae.com style) instead of
# expecting a single listing endpoint.
PATH_PLACEHOLDER_RE = re.compile(r"\{(year|q|qnum|quarter)\}")


def _quarter_vars(quarter: str, file_name: str | None = None) -> dict[str, str]:
    """Template values for endpoint paths, e.g. years/{year}/quarters/{q}."""
    year, qnum = quarter[:4], quarter[5]
    name = file_name or f"{quarter}.zip"
    return {"quarter": quarter, "year": year, "q": f"Q{qnum}", "qnum": qnum, "file": name, "name": name}


@dataclass
class RemoteFile:
    name: str
    quarter: str
    version: str
    size_bytes: int | None = None
    local_path: str | None = None  # drop-folder mode only

    def to_dict(self) -> dict:
        return asdict(self)


def quarter_of(name: str) -> str | None:
    m = QUARTER_RE.search(name)
    return f"{m.group(1)}Q{m.group(2)}" if m else None


def _first(item: dict, keys: tuple[str, ...]) -> Any:
    for k in keys:
        if item.get(k) not in (None, ""):
            return item[k]
    return None


def _find_records(payload: Any) -> list[dict]:
    """Find the list of file records in a JSON payload of unknown shape."""
    if isinstance(payload, list):
        if all(isinstance(x, dict) for x in payload):
            return payload
        if all(isinstance(x, str) for x in payload):
            return [{"name": x} for x in payload]
    if isinstance(payload, dict):
        for value in payload.values():
            found = _find_records(value)
            if found:
                return found
    return []


class FannieMaeApiSource:
    def __init__(self, cfg: Settings, session: requests.Session | None = None):
        missing = [
            n
            for n, v in {
                "FANNIE_TOKEN_URL": cfg.fannie_token_url,
                "FANNIE_CLIENT_ID": cfg.fannie_client_id,
                "FANNIE_CLIENT_SECRET": cfg.fannie_client_secret,
                "FANNIE_LIST_PATH": cfg.fannie_list_path,
                "FANNIE_FILE_URL_PATH": cfg.fannie_file_url_path,
            }.items()
            if not v
        ]
        if missing:
            raise RuntimeError(f"Fannie Mae API mode needs these settings in .env: {', '.join(missing)}")
        self.cfg = cfg
        self.http = session or requests.Session()
        self._token: str | None = None
        self._token_expires = 0.0

    # --- auth -------------------------------------------------------------
    def _bearer(self) -> str:
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        data = {"grant_type": "client_credentials"}
        if self.cfg.fannie_token_scope:
            data["scope"] = self.cfg.fannie_token_scope
        resp = self.http.post(
            self.cfg.fannie_token_url,
            data=data,
            auth=(self.cfg.fannie_client_id, self.cfg.fannie_client_secret),
            timeout=30,
        )
        resp.raise_for_status()
        body = resp.json()
        self._token = body["access_token"]
        self._token_expires = time.time() + int(body.get("expires_in", 900))
        return self._token

    def _headers(self) -> dict[str, str]:
        token = self._bearer()
        # api.fanniemae.com checks x-public-access-token; other portals use Authorization.
        headers = {
            "Authorization": f"Bearer {token}",
            "x-public-access-token": token,
            "Accept": "application/json",
        }
        if self.cfg.fannie_extra_headers:
            headers.update(json.loads(self.cfg.fannie_extra_headers))
        return headers

    def _get(self, path: str) -> requests.Response:
        url = path if path.startswith("http") else f"{self.cfg.fannie_api_base}/{path.lstrip('/')}"
        resp = self.http.get(url, headers=self._headers(), timeout=60)
        resp.raise_for_status()
        return resp

    # --- interface --------------------------------------------------------
    def list_files(self) -> list[RemoteFile]:
        if PATH_PLACEHOLDER_RE.search(self.cfg.fannie_list_path):
            return self._list_quarter_endpoints()
        records = _find_records(self._get(self.cfg.fannie_list_path).json())
        out: list[RemoteFile] = []
        for rec in records:
            name = _first(rec, NAME_KEYS)
            if not name or not str(name).lower().endswith(".zip"):
                continue
            q = quarter_of(str(name))
            if not q:
                continue
            size = _first(rec, SIZE_KEYS)
            version = _first(rec, VERSION_KEYS) or (f"size-{size}" if size else "unversioned")
            out.append(
                RemoteFile(
                    name=Path(str(name)).name,
                    quarter=q,
                    version=str(version),
                    size_bytes=int(size) if size else None,
                )
            )
        log.info("Fannie Mae API lists %d quarterly zip files", len(out))
        return out

    def _list_quarter_endpoints(self) -> list[RemoteFile]:
        """One GET per target quarter; a 404 just means that quarter isn't published yet.

        Note: this endpoint exposes no stable release/version field, so a quarter is
        ingested once; to reload a quarter after a new release, delete its manifest.
        """
        out: list[RemoteFile] = []
        for quarter in self.cfg.fannie_quarters:
            path = self.cfg.fannie_list_path.format(**_quarter_vars(quarter))
            try:
                payload = self._get(path).json()
            except (requests.HTTPError, ValueError) as err:
                log.info("Fannie Mae API: quarter %s not available (%s)", quarter, err)
                continue
            records = _find_records(payload)
            rec = records[0] if records else {}
            name = str(_first(rec, NAME_KEYS) or f"{quarter}.zip")
            if not name.lower().endswith(".zip"):
                name = f"{quarter}.zip"
            size = _first(rec, SIZE_KEYS)
            version = _first(rec, VERSION_KEYS) or (f"size-{size}" if size else "unversioned")
            out.append(
                RemoteFile(
                    name=Path(name).name,
                    quarter=quarter,
                    version=str(version),
                    size_bytes=int(size) if size else None,
                )
            )
        log.info(
            "Fannie Mae API: %d of %d target quarters available", len(out), len(self.cfg.fannie_quarters)
        )
        return out

    def signed_url(self, file_name: str) -> str:
        quarter = quarter_of(file_name)
        vars_ = _quarter_vars(quarter, file_name) if quarter else {"file": file_name, "name": file_name}
        path = self.cfg.fannie_file_url_path.format(**vars_)
        resp = self._get(path)
        if "json" in resp.headers.get("Content-Type", ""):
            body = resp.json()
            url = _first(body, URL_KEYS) if isinstance(body, dict) else None
            if not url and isinstance(body, dict):
                # look one level down, e.g. {"data": {"url": ...}}
                for v in body.values():
                    if isinstance(v, dict) and _first(v, URL_KEYS):
                        url = _first(v, URL_KEYS)
                        break
            if not url:
                # list of records, e.g. {"lphResponse": [{"s3Uri": ...}]}
                for rec in _find_records(body):
                    url = _first(rec, URL_KEYS)
                    if url:
                        break
        else:
            url = resp.text.strip().strip('"')
        if not url or not str(url).startswith("http"):
            raise RuntimeError(f"No signed URL in response for {file_name}: {resp.text[:300]}")
        return str(url)

    def fetch(self, remote: RemoteFile, dest: Path) -> dict:
        # Ask for the signed link only now: it expires in about an hour.
        url = self.signed_url(remote.name)
        return files.stream_download(url, dest, session=self.http)  # signed URL needs no auth header


class DropFolderSource:
    def __init__(self, cfg: Settings):
        self.dir = Path(cfg.fannie_drop_dir)

    def list_files(self) -> list[RemoteFile]:
        if not self.dir.exists():
            log.info("Drop folder %s does not exist yet", self.dir)
            return []
        out = []
        for p in sorted(self.dir.glob("*.zip")):
            q = quarter_of(p.name)
            if not q:
                continue
            st = p.stat()
            if time.time() - st.st_mtime < 60:
                continue  # still being copied in
            stamp = datetime.fromtimestamp(st.st_mtime, tz=UTC).strftime("%Y%m%dT%H%M%S")
            out.append(
                RemoteFile(
                    name=p.name,
                    quarter=q,
                    version=f"local-{stamp}-{st.st_size}",
                    size_bytes=st.st_size,
                    local_path=str(p),
                )
            )
        return out

    def fetch(self, remote: RemoteFile, dest: Path) -> dict:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(remote.local_path, dest)
        return {"size_bytes": dest.stat().st_size, "sha256": files.sha256_of(dest)}


def get_source(cfg: Settings):
    return FannieMaeApiSource(cfg) if cfg.fannie_api_mode else DropFolderSource(cfg)
