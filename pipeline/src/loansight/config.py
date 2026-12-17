"""Settings for the LoanSight ingestion layer, read from environment variables.

Every value has a default so DAG files still parse when a variable is missing.
Set real values in the .env file that docker-compose loads.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date

US_STATES = (
    "AL,AK,AZ,AR,CA,CO,CT,DE,DC,FL,GA,HI,ID,IL,IN,IA,KS,KY,LA,ME,MD,MA,MI,MN,MS,"
    "MO,MT,NE,NV,NH,NJ,NM,NY,NC,ND,OH,OK,OR,PA,RI,SC,SD,TN,TX,UT,VT,VA,WA,WV,WI,WY"
)


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


def _bool(name: str, default: bool) -> bool:
    return _env(name, str(default)).lower() in {"1", "true", "yes", "y"}


def current_quarter(today: date | None = None) -> str:
    d = today or date.today()
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def expand_quarters(spec: str) -> list[str]:
    """'2019Q1-2021Q4' or '2019Q1,2019Q2' -> ['2019Q1', ..., '2021Q4']."""
    out: list[str] = []
    for part in [p.strip().upper() for p in spec.split(",") if p.strip()]:
        m = re.fullmatch(r"(\d{4})Q([1-4])(?:-(\d{4})Q([1-4]))?", part)
        if not m:
            raise ValueError(f"Bad quarter spec: {part!r} (use 2019Q1 or 2019Q1-2021Q4)")
        y, q = int(m.group(1)), int(m.group(2))
        end_y, end_q = (int(m.group(3)), int(m.group(4))) if m.group(3) else (y, q)
        while (y, q) <= (end_y, end_q):
            out.append(f"{y}Q{q}")
            y, q = (y + 1, 1) if q == 4 else (y, q + 1)
    return out


def expand_years(spec: str) -> list[int]:
    """'2019-2021' or '2019,2020' -> [2019, 2020, 2021]."""
    years: list[int] = []
    for part in [p.strip() for p in spec.split(",") if p.strip()]:
        if "-" in part:
            a, b = part.split("-", 1)
            years.extend(range(int(a), int(b) + 1))
        else:
            years.append(int(part))
    return sorted(set(years))


@dataclass(frozen=True)
class Settings:
    # S3. Leave S3_ENDPOINT_URL empty for real AWS S3. Every key goes under S3_ROOT (loansight in the
    # course bucket, where infra/ limits every role to loansight/); bronze is S3_PREFIX under it.
    s3_bucket: str = field(default_factory=lambda: _env("S3_BUCKET", "loansight-data"))
    s3_root: str = field(default_factory=lambda: _env("S3_ROOT").strip("/"))
    s3_prefix: str = field(default_factory=lambda: _env("S3_PREFIX", "bronze").strip("/"))
    silver_prefix: str = field(default_factory=lambda: _env("SILVER_PREFIX", "silver").strip("/"))
    gold_prefix: str = field(default_factory=lambda: _env("GOLD_PREFIX", "gold").strip("/"))
    s3_endpoint_url: str = field(default_factory=lambda: _env("S3_ENDPOINT_URL"))
    aws_region: str = field(default_factory=lambda: _env("AWS_DEFAULT_REGION", "us-east-1"))

    # Local working space shared by Airflow and the Spark containers.
    shared_dir: str = field(default_factory=lambda: _env("SHARED_DIR", "/opt/shared"))
    keep_local_files: bool = field(default_factory=lambda: _bool("KEEP_LOCAL_FILES", False))

    # Fannie Mae Single-Family Loan Performance data. The scope is open-ended:
    # 2019 Q1 through today's quarter; quarters the API does not offer yet are
    # simply not listed. Set FANNIE_QUARTERS only to shrink a local test run.
    fannie_quarters: list[str] = field(
        default_factory=lambda: expand_quarters(_env("FANNIE_QUARTERS", f"2019Q1-{current_quarter()}"))
    )
    fannie_expected_fields: int = field(default_factory=lambda: int(_env("FANNIE_EXPECTED_FIELDS", "114")))
    fannie_poll_seconds: int = field(default_factory=lambda: int(_env("FANNIE_POLL_MINUTES", "15")) * 60)
    # API mode: these come from the Fannie Mae Developer Portal app (see README).
    # The API's POST /serving/reload, called after export_serving writes the pointer (api_reload.py).
    # Empty: no call. The key is the API's LOANSIGHT_API_KEY.
    api_reload_url: str = field(default_factory=lambda: _env("API_RELOAD_URL"))
    api_reload_key: str = field(default_factory=lambda: _env("API_RELOAD_KEY"))
    # Production's API, called only when a release is promoted (serving_promote.py).
    # Its key is production's LOANSIGHT_API_KEY.
    api_reload_production_url: str = field(default_factory=lambda: _env("API_RELOAD_PRODUCTION_URL"))
    api_reload_production_key: str = field(default_factory=lambda: _env("API_RELOAD_PRODUCTION_KEY"))
    fannie_token_url: str = field(default_factory=lambda: _env("FANNIE_TOKEN_URL"))
    fannie_client_id: str = field(default_factory=lambda: _env("FANNIE_CLIENT_ID"))
    fannie_client_secret: str = field(default_factory=lambda: _env("FANNIE_CLIENT_SECRET"))
    fannie_token_scope: str = field(default_factory=lambda: _env("FANNIE_TOKEN_SCOPE"))
    fannie_api_base: str = field(default_factory=lambda: _env("FANNIE_API_BASE").rstrip("/"))
    fannie_list_path: str = field(default_factory=lambda: _env("FANNIE_LIST_PATH"))
    fannie_file_url_path: str = field(default_factory=lambda: _env("FANNIE_FILE_URL_PATH"))
    fannie_extra_headers: str = field(default_factory=lambda: _env("FANNIE_EXTRA_HEADERS"))
    # Drop-folder mode: used when FANNIE_API_BASE is empty.
    fannie_drop_dir: str = field(
        default_factory=lambda: _env("FANNIE_DROP_DIR", "/opt/shared/drop/fannie_mae")
    )

    # HMDA (CFPB Data Browser API, no key needed).
    hmda_api_base: str = field(
        default_factory=lambda: _env(
            "HMDA_API_BASE", "https://ffiec.cfpb.gov/v2/data-browser-api/view"
        ).rstrip("/")
    )
    hmda_years: list[int] = field(default_factory=lambda: expand_years(_env("HMDA_YEARS", "2019-2025")))
    hmda_watch_new_years: bool = field(default_factory=lambda: _bool("HMDA_WATCH_NEW_YEARS", True))
    hmda_states: list[str] = field(
        default_factory=lambda: [
            s.strip().upper() for s in _env("HMDA_STATES", US_STATES).split(",") if s.strip()
        ]
    )
    # Data filters sent with every HMDA request; the API needs at least one.
    hmda_filters: str = field(default_factory=lambda: _env("HMDA_FILTERS", "loan_types=1"))
    hmda_poll_seconds: int = field(default_factory=lambda: int(_env("HMDA_POLL_MINUTES", "60")) * 60)

    @property
    def fannie_api_mode(self) -> bool:
        return bool(self.fannie_api_base)

    @property
    def latest_hmda_candidate_year(self) -> int:
        # HMDA for year N is published the following year, so N can be at most this year - 1.
        return date.today().year - 1

    @property
    def production_root(self) -> str:
        """Where production's own copy of gold, silver and its serving files lives (serving_promote.py)."""
        return f"{self.s3_root}/production"

    def path(self, *parts: str) -> str:
        """A key under S3_ROOT: path("manifests", "latest.json") -> loansight/manifests/latest.json."""
        return "/".join(p for p in [self.s3_root, *[p.strip("/") for p in parts]] if p)

    def key(self, *parts: str) -> str:
        """A bronze key: S3_ROOT/S3_PREFIX/parts."""
        return self.path(self.s3_prefix, *parts)

    def s3_uri(self, *parts: str) -> str:
        return f"s3://{self.s3_bucket}/{self.key(*parts)}"

    def s3a_uri(self, *parts: str) -> str:
        return f"s3a://{self.s3_bucket}/{self.key(*parts)}"

    def silver_s3a(self) -> str:
        """Root of the silver layer, e.g. s3a://bucket/loansight/silver (tables live under it)."""
        return f"s3a://{self.s3_bucket}/{self.path(self.silver_prefix)}"

    def gold_s3a(self) -> str:
        """Root of the gold layer, e.g. s3a://bucket/loansight/gold (tables live under it)."""
        return f"s3a://{self.s3_bucket}/{self.path(self.gold_prefix)}"


def get_settings() -> Settings:
    return Settings()
