"""Runtime infrastructure allowlist (AGENTS rule 5).

No new microservice, Kubernetes, Kafka, service mesh or datastore without a reviewed ADR and a
measured need. Every compose service, every Dockerfile base image and every datastore or broker
client library in the Python and npm manifests must be listed here with the decision that
admitted it (docs/DECISIONS.md); anything else fails.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

#: Image name (registry, tag and digest stripped) -> the decision that admitted it.
ALLOWED_IMAGES: dict[str, str] = {
    "postgres": "ADR Decision 2: PostgreSQL is runtime truth",
    "timescale/timescaledb": "ADR Decision 39: TimescaleDB Community Edition (PG 16), optional",
    "eurogas-nexus-postgres-ha": "ADR Decision 41: primary and hot standby (PostgreSQL 16 image)",
    "chrislusf/seaweedfs": "ADR Decision 41: S3 test double for the backup drills (test only)",
    "valkey/valkey": "ADR Decision 40: shared cache (Valkey), optional",
    "caddy": "NO ADR: the TLS gateway in front of the API (deployment roles); it predates rule 5 "
    "and has no decision record yet",
    "eurogas-nexus-demo": "the product's own API image (demo build)",
    "${EUROGAS_NEXUS_API_IMAGE}": "the product's own API image",
    "python": "base image of the product's API image",
    "node": "build stage for the web client inside the API image",
    "rust": "build stage for the native compute kernel inside the API image (ADR Decision 43)",
}

#: Compose service name -> what it runs. A service is a process of the product or one of the
#: admitted images above; a new name is a new runtime component and needs a decision.
ALLOWED_SERVICES: dict[str, str] = {
    "postgres": "ADR Decision 2",
    "pg-node1": "ADR Decision 41 (HA primary)",
    "pg-node2": "ADR Decision 41 (HA standby)",
    "pg-node1-backup": "ADR Decision 41 (continuous backup)",
    "pg-node2-backup": "ADR Decision 41 (continuous backup)",
    "objectstore": "ADR Decision 41 (backup drill S3 test double)",
    "valkey": "ADR Decision 40",
    "gateway": "the caddy TLS gateway (no ADR yet, see ALLOWED_IMAGES)",
    "api": "the API process (ADR Decision 40: several API processes)",
    "demo": "the API process, demo profile",
    "config-check": "one-shot configuration preflight of the API image",
    "migrate": "one-shot Alembic migration of the API image",
    "reference-seed": "one-shot reference-data seed of the API image",
    "scheduler": "the API image's scheduler process (small desk)",
    "public-ingestion": "the API image's public-ingestion scheduler",
    "public-ingestion-worker": "the API image's public-ingestion worker",
    "market-events": "the API image's outbox relay (ADR Decision 28, no broker)",
    "market-events-worker": "the API image's outbox relay (ADR Decision 28, no broker)",
    "monitoring-worker": "the API image's monitoring worker",
}

#: Python distributions that are a datastore, cache, broker, queue or orchestration client.
PYTHON_INFRA_CLIENTS = re.compile(
    r"^(?:psycopg.*|asyncpg|pg8000|sqlalchemy|alembic|redis|valkey|hiredis|duckdb|pymongo|motor|"
    r"kafka-python|confluent-kafka|aiokafka|pika|aio-pika|kombu|celery|rq|dramatiq|nats-py|"
    r"pyzmq|elasticsearch|opensearch-py|cassandra-driver|clickhouse-.*|influxdb.*|boto3|"
    r"botocore|aiobotocore|minio|s3fs|google-cloud-.*|azure-storage-.*|azure-cosmos|pymysql|"
    r"mysqlclient|mysql-connector-python|lmdb|rocksdict|plyvel|qdrant-client|chromadb|pymilvus|"
    r"weaviate-client|pinecone.*|neo4j|pymemcache|python-memcached|kubernetes|etcd3|"
    r"python-consul|ray|distributed|timescale.*|sqlite-utils|tinydb|zodb)$"
)
ALLOWED_PYTHON_CLIENTS: dict[str, str] = {
    "pg8000": "ADR Decision 2: the PostgreSQL driver",
    "psycopg": "ADR Decision 2: C-accelerated PostgreSQL driver (psycopg3) & native COPY",
    "sqlalchemy": "ADR Decision 2: the PostgreSQL access layer",
    "alembic": "ADR Decision 2: schema migrations",
    "valkey": "ADR Decision 40: shared cache client (optional)",
    "duckdb": "ADR Decision 43: embedded in-process OLAP over PostgreSQL reads, no server",
}

NPM_INFRA_CLIENTS = re.compile(
    r"^(?:pg|postgres|redis|ioredis|kafkajs|amqplib|mongodb|mongoose|mysql2?|sqlite3?|"
    r"better-sqlite3|sql\.js|@duckdb/.*|duckdb|nats|zeromq|@elastic/.*|@aws-sdk/client-s3|"
    r"minio|@kubernetes/.*|ioredis-mock|typeorm|prisma|@prisma/.*|knex|sequelize)$"
)
ALLOWED_NPM_CLIENTS: dict[str, str] = {}

#: A Kubernetes manifest, Helm chart, kustomization or mesh resource anywhere in the tree.
ORCHESTRATION_FILES = re.compile(
    r"(?:^|/)(?:Chart\.ya?ml|kustomization\.ya?ml|helmfile\.ya?ml|skaffold\.ya?ml)$"
)
ORCHESTRATION_KINDS = re.compile(
    r"^kind:\s*(?:Deployment|StatefulSet|DaemonSet|Pod|ReplicaSet|Ingress|VirtualService|"
    r"DestinationRule|Gateway|ServiceEntry|Kafka|KafkaTopic|HelmRelease|Kustomization)\s*$",
    re.MULTILINE,
)


def _tracked(*patterns: str) -> list[str]:
    return subprocess.run(
        ["git", "ls-files", *patterns], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()


def _image_name(reference: str) -> str:
    name = reference.split("@", 1)[0]
    if name.startswith("${") and ":-" in name:
        name = name.split(":-", 1)[1].rstrip("}")
    if not name.startswith("${"):
        last = name.rsplit("/", 1)[-1]
        if ":" in last:
            name = name[: name.rfind(":")]
    for prefix in ("docker.io/library/", "docker.io/"):
        name = name.removeprefix(prefix)
    return name


def _compose_files() -> list[str]:
    files = []
    for path in _tracked("*.yml", "*.yaml"):
        if "node_modules" in path or path.startswith(".github/"):
            continue
        data = yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("services"), dict):
            files.append(path)
    return files


def test_every_compose_service_and_image_is_admitted() -> None:
    compose = _compose_files()
    assert len(compose) >= 5, compose
    unknown: list[str] = []
    for path in compose:
        services = yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))["services"]
        for name, service in services.items():
            if name not in ALLOWED_SERVICES:
                unknown.append(f"{path}: service {name}")
            image = (service or {}).get("image")
            if image and _image_name(image) not in ALLOWED_IMAGES:
                unknown.append(f"{path}: image {image}")
    assert not unknown, (
        "AGENTS rule 5: no new runtime component without a reviewed ADR and a measured need. Add "
        f"it to the allowlist with its decision, or remove it: {unknown}"
    )


def test_every_dockerfile_base_image_is_admitted() -> None:
    dockerfiles = [p for p in _tracked() if re.search(r"(?:^|/)(?:Docker|Container)file[^/]*$", p)]
    assert dockerfiles
    unknown: list[str] = []
    for path in dockerfiles:
        stages: set[str] = set()
        for match in re.finditer(
            r"^FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?",
            (ROOT / path).read_text(encoding="utf-8"),
            re.MULTILINE | re.IGNORECASE,
        ):
            image, stage = match.group(1), match.group(2)
            if image not in stages and _image_name(image) not in ALLOWED_IMAGES:
                unknown.append(f"{path}: FROM {image}")
            if stage:
                stages.add(stage)
    assert not unknown, f"AGENTS rule 5: base image not in the allowlist: {unknown}"


def _images_and_services_in_use() -> tuple[set[str], set[str]]:
    images: set[str] = set()
    services: set[str] = set()
    for path in _compose_files():
        for name, service in yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))[
            "services"
        ].items():
            services.add(name)
            if (service or {}).get("image"):
                images.add(_image_name(service["image"]))
    for path in _tracked():
        if not re.search(r"(?:^|/)(?:Docker|Container)file[^/]*$", path):
            continue
        for match in re.finditer(
            r"^FROM\s+(?:--\S+\s+)*(\S+)",
            (ROOT / path).read_text(encoding="utf-8"),
            re.MULTILINE | re.IGNORECASE,
        ):
            images.add(_image_name(match.group(1)))
    return images, services


def test_every_allowlisted_image_and_service_is_still_in_use() -> None:
    images, services = _images_and_services_in_use()
    stale_images = sorted(set(ALLOWED_IMAGES) - images)
    stale_services = sorted(set(ALLOWED_SERVICES) - services)
    assert not stale_images and not stale_services, (
        "allowlist entries nothing uses any more; remove them so the list stays the runtime "
        f"inventory: images {stale_images}, services {stale_services}"
    )


def _python_distributions() -> set[str]:
    names: set[str] = set()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    requirements = list(project.get("dependencies", []))
    for extra in project.get("optional-dependencies", {}).values():
        requirements.extend(extra)
    for lock in ROOT.glob("requirements*.lock"):
        requirements.extend(lock.read_text(encoding="utf-8").splitlines())
    for requirement in requirements:
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
        if match:
            names.add(match.group(1).lower().replace("_", "-"))
    return names


def test_every_datastore_or_broker_client_is_admitted() -> None:
    python = {name for name in _python_distributions() if PYTHON_INFRA_CLIENTS.match(name)}
    npm: set[str] = set()
    for lock in (ROOT / "clients").glob("*/package-lock.json"):
        for key in json.loads(lock.read_text(encoding="utf-8")).get("packages", {}):
            if "node_modules/" in key:
                name = key.rsplit("node_modules/", 1)[1]
                if NPM_INFRA_CLIENTS.match(name):
                    npm.add(name)
    unknown = sorted(python - set(ALLOWED_PYTHON_CLIENTS)) + sorted(npm - set(ALLOWED_NPM_CLIENTS))
    assert not unknown, (
        "AGENTS rule 5: a datastore, cache, broker or orchestration client is a new runtime "
        f"component; it needs a reviewed ADR and an allowlist entry: {unknown}"
    )
    stale = sorted(set(ALLOWED_PYTHON_CLIENTS) - python)
    assert not stale, f"allowlisted clients that are no longer dependencies: {stale}"


def test_no_kubernetes_helm_or_service_mesh_manifest() -> None:
    found = [path for path in _tracked() if ORCHESTRATION_FILES.search(path)]
    for path in _tracked("*.yml", "*.yaml"):
        if "node_modules" in path:
            continue
        if ORCHESTRATION_KINDS.search((ROOT / path).read_text(encoding="utf-8")):
            found.append(path)
    assert not found, (
        "AGENTS rule 5: no Kubernetes, Helm, Kafka or service mesh without a reviewed ADR: "
        f"{found}"
    )
