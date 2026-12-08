"""Private content-addressed originals and derivative assets in the configured S3 bucket."""

import hashlib
import os
from datetime import UTC, datetime, timedelta
from functools import cache
from uuid import uuid4

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from psycopg.types.json import Jsonb

from .store import Problem, checked, read_one

MAX_BYTES = 32 * 1024 * 1024
TYPES = {
    "dwg": {"image/vnd.dwg", "application/acad", "application/octet-stream"},
    "csv": {"text/csv"},
    "specialist_result": {"application/json"},
    "pdf": {"application/pdf"},
    "image": {"image/png", "image/jpeg"},
    "ifc": {"application/x-step", "application/ifc", "application/octet-stream"},
    "dxf": {
        "image/vnd.dxf",
        "application/dxf",
        "application/octet-stream",
        "image/x-dxf",
    },
}


@cache
def client():
    return boto3.client(
        "s3", region_name="us-east-1", endpoint_url=os.environ["S3_ENDPOINT"]
    )


def get_blob(key):
    try:
        stream = client().get_object(Bucket=os.environ["S3_BUCKET"], Key=key)["Body"]
        try:
            return stream.read()
        finally:
            stream.close()
    except (ClientError, BotoCoreError) as exc:
        raise Problem(
            503, "STORAGE_UNAVAILABLE", "Cannot read the stored file."
        ) from exc


def put_blob(project, category, data):
    digest = hashlib.sha256(data).hexdigest()
    key = f"projects/{project}/{category}/{digest}"
    try:
        try:
            client().head_object(Bucket=os.environ["S3_BUCKET"], Key=key)
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
            client().put_object(Bucket=os.environ["S3_BUCKET"], Key=key, Body=data)
        if hashlib.sha256(get_blob(key)).hexdigest() != digest:
            raise Problem(
                503, "STORAGE_INTEGRITY", "Stored bytes do not match the content hash."
            )
    except (ClientError, BotoCoreError) as exc:
        raise Problem(503, "STORAGE_UNAVAILABLE", "Cannot store the file.") from exc
    return key, digest


def detect(data, declared_kind=None):
    h = data[:65536]
    # Identifies archived DWG bytes only. DXF is still the import reader's input.
    if bytes(h[:6]) in {b"AC1012", b"AC1014", b"AC1015", b"AC1018", b"AC1021", b"AC1024", b"AC1027", b"AC1032"}:
        return "dwg", "image/vnd.dwg"
    if h.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"{"):
        return "specialist_result", "application/json"
    if h.startswith(b"%PDF-"):
        return "pdf", "application/pdf"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "image/png"
    if h.startswith(b"\xff\xd8\xff"):
        return "image", "image/jpeg"
    if h.lstrip().startswith(b"ISO-10303-21;") and b"IFC" in h.upper():
        return "ifc", "application/x-step"
    import re

    if h.startswith(b"AutoCAD Binary DXF") or re.search(
        rb"(?:^|\n)\s*0\s*\r?\nSECTION\s*\r?\n\s*2\s*\r?\n", h
    ):
        return "dxf", "image/vnd.dxf"
    if declared_kind == "csv":
        from .adapters.tabular import parse

        try:
            parse(data)
        except ValueError as exc:
            raise Problem(422, "INVALID_CSV", "Use a UTF-8 CSV with a unique header and matching rows.") from exc
        return "csv", "text/csv"
    raise Problem(
        422, "UNSUPPORTED_FORMAT", "The file header is unrecognized or damaged."
    )


def policy(db, p):
    return db.execute(
        "SELECT document->>'data_policy' AS policy FROM projects WHERE project_id=%s",
        (p,),
    ).fetchone()["policy"]


def reserve(db, p, actor, body):
    checked("UploadRequest", body)
    if body["kind"] not in TYPES or body["mime_type"] not in TYPES[body["kind"]]:
        raise Problem(
            422, "UNSUPPORTED_FORMAT", "Choose a supported file format and MIME type."
        )
    if body["kind"] == "specialist_result":
        from . import specialist_results

        if body["size_bytes"] > specialist_results.MAX_BYTES:
            raise Problem(413, "FILE_TOO_LARGE", "A specialist JSON report must be at most 2 MiB.")
    if body["size_bytes"] > MAX_BYTES:
        raise Problem(413, "FILE_TOO_LARGE", "Maximum upload size is 32 MiB.")
    if len(body["name"]) > 240 or any(
        c in body["name"] for c in ("/", "\\", "\0", "\r", "\n")
    ):
        raise Problem(422, "INVALID_FILENAME", "Use a file name without a directory.")
    pol = policy(db, p)
    if pol == "synthetic_only" and not body["synthetic"]:
        raise Problem(
            403, "SOURCE_POLICY_DENIED", "This project accepts synthetic sources only."
        )
    if body.get("allow_external_ai") is True and (pol != "external_ai_allowed" or body["kind"] == "dwg"):
        raise Problem(
            403,
            "EXTERNAL_AI_DENIED",
            "External transmission is disabled for this project.",
        )
    source_policy = (
        "external_ai_disabled"
        if pol == "external_ai_allowed" and (body.get("allow_external_ai") is False or body["kind"] == "dwg")
        else pol
    )
    uid = str(uuid4())
    old = db.execute(
        "SELECT id,document FROM source_versions WHERE project_id=%s AND document->>'sha256'=%s AND document->'synthetic'=%s",
        (p, body["sha256"], Jsonb(body["synthetic"])),
    ).fetchone()
    if (
        old
        and "allow_external_ai" in body
        and (old["document"].get("data_policy") == "external_ai_allowed")
        != body["allow_external_ai"]
    ):
        raise Problem(
            409,
            "SOURCE_POLICY_CONFLICT",
            "These bytes already have an immutable source policy. Use the existing version.",
        )
    from uuid import NAMESPACE_URL, uuid5

    sid = str(
        uuid5(NAMESPACE_URL, f"groundcheck/{p}/{body['sha256']}/{body['synthetic']}")
    )
    until = datetime.now(UTC) + timedelta(minutes=20)
    session = checked(
        "UploadSession",
        {
            "upload_id": uid,
            "source_version_id": old["id"] if old else sid,
            "upload_url": f"/api/v1/projects/{p}/uploads/{uid}/content",
            "expires_at": until.isoformat(),
        },
    )
    db.execute(
        "INSERT INTO uploads(project_id,id,actor,request,session,data_policy,expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (p, uid, actor, Jsonb(body), Jsonb(session), source_policy, until),
    )
    return session


def own_upload(db, p, uid, actor):
    row = read_one(db, "uploads", "id", p, uid)
    if row["actor"] != actor:
        raise Problem(403, "FORBIDDEN", "This upload belongs to another user.")
    if row["expires_at"] < datetime.now(UTC) and not row["source_id"]:
        raise Problem(410, "UPLOAD_EXPIRED", "Reserve another upload.")
    return row


def receive(db, p, uid, actor, data):
    row = own_upload(db, p, uid, actor)
    req = row["request"]
    if (
        len(data) != req["size_bytes"]
        or hashlib.sha256(data).hexdigest() != req["sha256"]
    ):
        raise Problem(
            422, "CONTENT_MISMATCH", "Size or SHA-256 differs from the reservation."
        )
    kind, mime = detect(data, req["kind"])
    if kind != req["kind"] or (kind == "image" and mime != req["mime_type"]):
        raise Problem(
            422, "FORMAT_MISMATCH", "File signature differs from the declaration."
        )
    if policy(db, p) == "synthetic_only" and not req["synthetic"]:
        raise Problem(403, "SOURCE_POLICY_DENIED", "Synthetic sources required.")
    if kind == "specialist_result":
        from . import specialist_results

        specialist_results.parse(data)
    put_blob(p, "originals", bytes(data))
    db.execute(
        "UPDATE uploads SET received=true WHERE project_id=%s AND id=%s", (p, uid)
    )
    return checked("BytesStored", {"upload_id": uid, "size_bytes": len(data)})


def finalize(db, p, actor, body):
    checked("FinalizeUpload", body)
    row = own_upload(db, p, body["upload_id"], actor)
    req = row["request"]
    if not row["received"] or req["sha256"] != body["sha256"]:
        raise Problem(
            422, "CONTENT_MISMATCH", "Upload and verify the reserved bytes first."
        )
    if policy(db, p) == "synthetic_only" and not req["synthetic"]:
        raise Problem(403, "SOURCE_POLICY_DENIED", "Synthetic sources required.")
    sid = row["session"]["source_version_id"]
    key = f"projects/{p}/originals/{req['sha256']}"
    data = get_blob(key)
    if (
        len(data) != req["size_bytes"]
        or hashlib.sha256(data).hexdigest() != req["sha256"]
    ):
        raise Problem(503, "STORAGE_INTEGRITY", "Invalid original bytes.")
    _, mime = detect(data, req["kind"])
    source = checked(
        "SourceVersion",
        {k: req[k] for k in ("kind", "synthetic", "name", "size_bytes", "sha256")}
        | {
            "mime_type": mime,
            "source_version_id": sid,
            "storage_key": key,
            "project_id": p,
            "revision_label": req["sha256"][:12],
            "status": "processed" if req["kind"] == "specialist_result" else "uploaded",
            "data_policy": row["data_policy"],
        },
    )
    db.execute(
        "INSERT INTO source_versions VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
        (p, sid, Jsonb(source)),
    )
    saved = read_one(db, "source_versions", "id", p, sid)["document"]
    if (
        "allow_external_ai" in req
        and (saved.get("data_policy") == "external_ai_allowed")
        != req["allow_external_ai"]
    ):
        raise Problem(
            409,
            "SOURCE_POLICY_CONFLICT",
            "Another upload already pinned a different policy for these bytes.",
        )
    db.execute(
        "UPDATE uploads SET source_id=%s WHERE project_id=%s AND id=%s",
        (sid, p, row["id"]),
    )
    if saved["kind"] == "specialist_result":
        from . import specialist_results

        specialist_results.register(db, p, saved, data)
    return saved
