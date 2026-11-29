"""Manual HTTP upload interruption diagnostic; never counts as a Hermes run."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
from uuid import UUID

from candidate_endpoint import configuration, candidate_token


async def probe(config_path, source, request_id, output):
    from types import SimpleNamespace
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    from upload_client import load_state, upload_url

    config = configuration(config_path)
    if os.environ.get("STL_CANDIDATE") != "mac-intelligence-20261117":
        raise ValueError("Explicit candidate environment required")
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "api"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.conf import settings
    from catalog.models import DocumentRevision
    from asgiref.sync import sync_to_async
    if str(settings.DATABASES["default"]["NAME"]) != "stl_candidate":
        raise ValueError("Candidate database required")
    lab = Path(config_path).resolve().parent
    for key in ("MEDIA_ROOT", "NAS_INCOMING_ROOT", "NAS_ORIGINAL_ROOT", "NAS_PUBLIC_ROOT", "NAS_BACKUP_ROOT"):
        if not Path(getattr(settings, key)).resolve().is_relative_to(lab):
            raise ValueError("Upload storage is outside the isolated lab: " + key)
    source = Path(source).resolve()
    if source.suffix.lower() != ".pdf" or source.stat().st_size <= settings.MAX_UPLOAD_CHUNK_BYTES:
        raise ValueError("Use an authorized real PDF with more than one chunk")
    titles = await sync_to_async(list)(DocumentRevision.objects.filter(
        asset__edition__work_id__in=config["allowed_work_ids"]).values_list("asset__edition__work__title", flat=True))
    if not any(title in source.name for title in titles):
        raise ValueError("PDF filename must identify a selected authorized work")
    with source.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("PDF signature missing")
        stream.seek(0)
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    os.environ["STL_MCP_CANDIDATE_CONFIG"] = str(Path(config_path).resolve())
    args = SimpleNamespace(endpoint=config["mcp_url"], files=[str(source)], request_id=str(UUID(request_id)),
        resume=None, access="registered", ocr="skip", duplicates="block_exact")
    state_path, state = load_state(args)
    async with httpx2.AsyncClient(headers={"Authorization": "Bearer " + candidate_token()},
            timeout=180, trust_env=False, follow_redirects=False) as http:
        async with Client(streamable_http_client(args.endpoint, http_client=http), mode="legacy", read_timeout_seconds=180) as client:
            payload = {"request_id": state["request_id"], "files": [{k: row[k] for k in ("name", "size")} for row in state["files"]], "policy": state["policy"]}
            result = await client.call_tool("stl_prepare_uploads", payload)
            prepared = result.structured_content
            if result.is_error or not prepared or not prepared.get("ok"):
                raise ValueError("Prepare failed: " + str(prepared))
            remote = prepared["files"][0]
            url = upload_url(args.endpoint, remote["upload_path"])
            response = await http.get(url)
            response.raise_for_status()
            before = response.json()
            if before.get("transfer_complete") or before.get("received_indices"):
                raise ValueError("This diagnostic already sent a chunk; resume the original request")
            with source.open("rb") as stream:
                first = stream.read(prepared["chunk_bytes"])
            response = await http.put(url + "/0", content=first, headers={"Content-Type": "application/octet-stream"})
            response.raise_for_status()
            # POST/PUT acknowledgement does not promise received_indices;
            # the existing GET route is authoritative for resume state.
            response = await http.get(url)
            response.raise_for_status()
            partial = response.json()
            if not partial.get("ok") or partial.get("transfer_complete") or partial.get("received_indices") != [0]:
                raise ValueError("First-chunk state differs from the expected incomplete transfer")
    report = {"kind": "manual_protocol_diagnostic_not_hermes", "request_id": state["request_id"],
        "batch_id": prepared["batch_id"], "file_sha256": checksum, "bytes": source.stat().st_size,
        "chunk_bytes": prepared["chunk_bytes"], "partial": partial, "resume_record": str(state_path),
        "client_closed_after_first_chunk": True, "published": False}
    with Path(output).open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps({key: report[key] for key in ("kind", "request_id", "batch_id", "bytes", "chunk_bytes", "client_closed_after_first_chunk")}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    asyncio.run(probe(args.config, args.source, args.request_id, args.output))
