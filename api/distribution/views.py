from common.permissions import CanReadLibrary
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.http import FileResponse, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.utils.http import content_disposition_header
from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import OpenApiParameter, extend_schema
from drf_spectacular.types import OpenApiTypes

from catalog.models import Asset, OcrStatus, ReaderRenditionPolicy
from catalog.public_response_serializers import ReaderAssetAccessSerializer
from catalog.services.publication_eligibility import active_asset_q, active_document_q
from accounts.ownership import is_library_owner
from common.permissions import (
    CanConfigureProviders,
    CanManageProviders,
    CanRunBackup,
    CanViewEvidence,
)

from .models import BackupJob, CloudBudgetPolicy, CloudObject, CloudProvider, CloudUsageSnapshot
from .serializers import BackupJobSerializer, CloudProviderSerializer, CloudUsageSnapshotSerializer
from .services import CloudNotReady, signed_read_url, validated_ocr_rendition


def _public_asset(asset_id, request=None):
    """Resolve the stable public reader anchor.

    Public URLs continue to use the current normalized asset id because pages,
    passages and reader notes already reference it.  The file selected for the
    visual layer is resolved separately and can safely fall back.
    """
    asset = get_object_or_404(
        Asset.objects.filter(active_asset_q(asset_prefix="")).select_related("edition"),
        pk=asset_id,
        kind=Asset.Kind.NORMALIZED,
        status=Asset.Status.READY,
    )
    access_status = asset.access_status
    if access_status == Asset.AccessStatus.REGISTERED and not (
        request and request.user and request.user.is_authenticated
    ):
        from rest_framework.exceptions import NotAuthenticated

        raise NotAuthenticated("该文献仅向登录读者开放。")
    if access_status in {Asset.AccessStatus.PRIVATE, Asset.AccessStatus.RESTRICTED}:
        role = getattr(getattr(request, "user", None), "role", "")
        if role not in {"admin", "editor", "reviewer"}:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("该文献仅向书库工作人员开放。")
    return asset


def _reader_file_asset(anchor: Asset) -> tuple[Asset, str]:
    policy = anchor.edition.reader_rendition_policy
    if policy == ReaderRenditionPolicy.OCR:
        ocr_asset = validated_ocr_rendition(anchor)
        if ocr_asset is not None:
            return ocr_asset, ""
        return anchor, "管理员指定了 OCR PDF，但没有通过验证的版本，已回退到原始阅读副本。"
    # AUTO intentionally keeps the visual canvas on the immutable source copy.
    # OCR is delivered by the independent page text layer.
    return anchor, ""


def _download_file_asset(anchor: Asset) -> tuple[Asset, str]:
    from catalog.services.outline_exports import current_download_copy
    outline_copy = current_download_copy(anchor)
    if outline_copy is not None:
        return outline_copy, ""
    if anchor.edition.ocr_status == OcrStatus.SUCCEEDED:
        ocr_asset = validated_ocr_rendition(anchor)
        if ocr_asset is not None:
            return ocr_asset, ""
        return anchor, "OCR 文字已完成，但可搜索下载副本尚未通过验证，已提供原始 PDF。"
    return anchor, ""


def _download_mode(request) -> str:
    value = str(request.query_params.get("download") or "").strip().casefold()
    if value == "original":
        return "original"
    if value in {"1", "true"}:
        return "preferred"
    return ""


def _access_metadata(anchor: Asset, served: Asset, fallback_reason: str) -> dict:
    edition = anchor.edition
    source = anchor.source_asset
    return {
        "requested_asset_id": str(anchor.id),
        "served_asset_id": str(served.id),
        "source_artifact_id": str(source.id) if source else None,
        "rendition": served.kind,
        "reader_rendition_policy": edition.reader_rendition_policy,
        "reader_fallback_reason": fallback_reason,
        "sha256": served.sha256,
        "page_count": served.page_count or anchor.page_count,
        "ocr_status": edition.ocr_status,
        "ocr_text_available": (
            edition.ocr_status == OcrStatus.SUCCEEDED
            and Asset.objects.filter(active_document_q(asset_prefix=""), pk=anchor.pk).exists()
        ),
        "page_label_status": edition.page_label_status,
        "semantic_index_status": edition.current_index_status,
    }


def _range_bounds(value: str, size: int):
    if not value.startswith("bytes=") or "," in value:
        return None
    raw_start, separator, raw_end = value.removeprefix("bytes=").partition("-")
    if not separator:
        return None
    try:
        if raw_start:
            start = int(raw_start)
            end = int(raw_end) if raw_end else size - 1
        else:
            suffix = int(raw_end)
            if suffix <= 0:
                return None
            start = max(size - suffix, 0)
            end = size - 1
    except ValueError:
        return None
    if start < 0 or start >= size or end < start:
        return None
    return start, min(end, size - 1)


def _file_chunk_iterator(path: Path, start: int, length: int, chunk_size: int = 64 * 1024):
    with path.open("rb") as handle:
        handle.seek(start)
        remaining = length
        while remaining:
            chunk = handle.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _asset_file_headers(response, *, sha256: str, access_status: str):
    response["Accept-Ranges"] = "bytes"
    response["X-Content-Type-Options"] = "nosniff"
    response["ETag"] = f'"{sha256}"'
    response["Cache-Control"] = "private, no-store, no-transform"
    patch_vary_headers(response, ("Cookie", "Authorization"))
    return response


def _x_accel_response(
    path: Path,
    *,
    filename: str,
    as_attachment: bool,
    sha256: str,
    access_status: str,
):
    try:
        relative_path = path.resolve().relative_to(settings.NAS_PUBLIC_ROOT.resolve())
    except ValueError:
        return None
    prefix = settings.X_ACCEL_REDIRECT_PREFIX.rstrip("/") + "/"
    response = HttpResponse(status=200, content_type="application/pdf")
    response["X-Accel-Redirect"] = prefix + quote(relative_path.as_posix(), safe="/")
    response["Content-Length"] = str(path.stat().st_size)
    disposition = content_disposition_header(as_attachment, filename)
    if disposition:
        response["Content-Disposition"] = disposition
    return _asset_file_headers(
        response,
        sha256=sha256,
        access_status=access_status,
    )


class AssetAccessView(APIView):
    permission_classes = [CanReadLibrary]

    @extend_schema(
        responses=ReaderAssetAccessSerializer,
        parameters=[OpenApiParameter("download", str, description="original selects the original PDF; 1 or true selects the preferred download.")],
    )
    def get(self, request, asset_id):
        anchor = _public_asset(asset_id, request)
        download_mode = _download_mode(request)
        downloading = bool(download_mode)
        if download_mode == "original":
            asset, fallback_reason = anchor, ""
        elif download_mode == "preferred":
            asset, fallback_reason = _download_file_asset(anchor)
        else:
            asset, fallback_reason = _reader_file_asset(anchor)
        cloud_object = asset.cloud_objects.filter(status=CloudObject.Status.READY).select_related("provider").first()
        if (
            cloud_object is None
            and asset.pk != anchor.pk
            and (
                settings.REQUIRE_CLOUD_FOR_PUBLICATION
                or not settings.ALLOW_LOCAL_PUBLIC_ASSET_ACCESS
            )
        ):
            asset = anchor
            fallback_reason = "所选派生文件没有可用公开副本，已回退到原始阅读副本。"
            cloud_object = asset.cloud_objects.filter(status=CloudObject.Status.READY).select_related("provider").first()
        metadata = _access_metadata(anchor, asset, fallback_reason)
        if cloud_object:
            try:
                expires_in = settings.S3_SIGNED_URL_TTL_SECONDS
                url = signed_read_url(
                    cloud_object,
                    expires_in=expires_in,
                    download_filename=asset.edition.canonical_filename,
                    attachment=downloading,
                )
                preferred_download, _download_fallback = _download_file_asset(anchor)
                download_object = preferred_download.cloud_objects.filter(
                    status=CloudObject.Status.READY,
                ).select_related("provider").first()
                download_url = (
                    signed_read_url(
                        download_object,
                        expires_in=expires_in,
                        download_filename=preferred_download.edition.canonical_filename,
                        attachment=True,
                    )
                    if download_object
                    else url
                )
                download_asset = preferred_download if download_object else asset
                original_object = anchor.cloud_objects.filter(
                    status=CloudObject.Status.READY,
                ).select_related("provider").first()
                original_download_url = (
                    signed_read_url(
                        original_object,
                        expires_in=expires_in,
                        download_filename=anchor.edition.canonical_filename,
                        attachment=True,
                    )
                    if original_object
                    else download_url
                )
            except CloudNotReady as exc:
                return Response({"detail": str(exc)}, status=503)
            return Response(
                {
                    "url": url,
                    "download_url": download_url,
                    "original_download_url": original_download_url,
                    "download_rendition": download_asset.kind,
                    "source": "cloud",
                    "expires_in": expires_in,
                    "supports_range": True,
                    "download_filename": asset.edition.canonical_filename,
                    "edition_id": str(asset.edition_id),
                    **metadata,
                }
            )
        if settings.ALLOW_LOCAL_PUBLIC_ASSET_ACCESS and not settings.REQUIRE_CLOUD_FOR_PUBLICATION:
            from .edge import observe, pinned_auto, regional_opt_in
            preferred_download = asset if download_mode == "preferred" else _download_file_asset(anchor)[0]
            def address(name):
                return request.build_absolute_uri(reverse(name, kwargs={"asset_id": anchor.id}))
            original = address("asset-file")
            file_url = download_url = original
            if regional_opt_in(request):
                accelerated = address("asset-edge-file")
                if observe(anchor, preferred_download, "preferred", 0, selected=True):
                    download_url = accelerated
                if not download_mode:
                    if observe(anchor, asset, "", 0, selected=True):
                        file_url = accelerated
                    elif asset.pk == anchor.pk and download_url == accelerated:
                        candidate, pin = pinned_auto(anchor, download=preferred_download)
                        if candidate:
                            file_url = accelerated + "?reading_copy=" + pin
                            metadata = _access_metadata(anchor, candidate, "")
            download_url += "?download=1"
            original_download_url = original + "?download=original"
            if download_mode:
                file_url = original_download_url if download_mode == "original" else download_url
            return Response(
                {
                    "url": file_url,
                    "download_url": download_url,
                    "original_download_url": original_download_url,
                    "download_rendition": preferred_download.kind,
                    "source": "local-nas",
                    "expires_in": None,
                    "supports_range": True,
                    "download_filename": asset.edition.canonical_filename,
                    "edition_id": str(asset.edition_id),
                    **metadata,
                }
            )
        return Response({"detail": "公开阅读副本尚未就绪。"}, status=503)


class AssetFileView(APIView):
    permission_classes = [CanReadLibrary]

    def _local_file_available(self) -> bool:
        return bool(
            settings.ALLOW_LOCAL_PUBLIC_ASSET_ACCESS
            and not settings.REQUIRE_CLOUD_FOR_PUBLICATION
        )

    def _resolve_file_assets(self, request, asset_id) -> tuple[Asset, Asset, str]:
        anchor = _public_asset(asset_id, request)
        download_mode = _download_mode(request)
        asset, _fallback_reason = (
            (anchor, "")
            if download_mode == "original"
            else _download_file_asset(anchor)
            if download_mode == "preferred"
            else _reader_file_asset(anchor)
        )
        if not download_mode and "reading_copy" in request.query_params:
            from .edge import pinned_auto
            asset, _ = pinned_auto(anchor, request.query_params["reading_copy"])
        return anchor, asset, download_mode

    def _response_access_status(self, anchor: Asset) -> str:
        return anchor.access_status

    @extend_schema(responses={200: None})
    def head(self, request, asset_id):
        if not self._local_file_available():
            return Response({"detail": "本地阅读副本未开放。"}, status=404)
        anchor, asset, download_mode = self._resolve_file_assets(request, asset_id)
        access_status = self._response_access_status(anchor)
        try:
            path = Path(asset.file.path)
        except (NotImplementedError, ValueError):
            return Response({"detail": "本地阅读副本不可用。"}, status=404)
        if not path.is_file():
            return Response({"detail": "本地阅读副本不存在。"}, status=404)
        response = HttpResponse(status=200, content_type="application/pdf")
        response["Content-Length"] = str(path.stat().st_size)
        _asset_file_headers(
            response,
            sha256=asset.sha256,
            access_status=access_status,
        )
        disposition = content_disposition_header(
            bool(download_mode),
            asset.edition.canonical_filename or path.name,
        )
        if disposition:
            response["Content-Disposition"] = disposition
        return response

    @extend_schema(
        parameters=[
            OpenApiParameter("download", str, OpenApiParameter.QUERY, enum=["1", "true", "original"]),
            OpenApiParameter("Range", str, OpenApiParameter.HEADER, description="One bytes range; unsupported or unsatisfiable ranges return 416."),
            OpenApiParameter("Accept-Ranges", str, OpenApiParameter.HEADER, response=[200, 206, 416]),
            OpenApiParameter("Content-Range", str, OpenApiParameter.HEADER, response=[206, 416]),
            OpenApiParameter("Content-Length", int, OpenApiParameter.HEADER, response=[200, 206]),
            OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 206]),
        ],
        responses={(200, "application/pdf"): OpenApiTypes.BINARY,
                   (206, "application/pdf"): OpenApiTypes.BINARY, 416: None},
    )
    def get(self, request, asset_id):
        if not self._local_file_available():
            return Response({"detail": "本地阅读副本未开放。"}, status=404)
        anchor, asset, download_mode = self._resolve_file_assets(request, asset_id)
        access_status = self._response_access_status(anchor)
        from .edge import regional_opt_in
        if access_status != Asset.AccessStatus.PRIVATE and regional_opt_in(request) and (
            not settings.PUBLIC_DEPLOYMENT_MODE or (
                settings.X_ACCEL_REDIRECT_ENABLED and request.headers.get("X-Use-X-Accel") == "1"
            )
        ):
            # Only after the usual session, publication, rights and edition checks.
            # No URL or bearer token. This empty response is consumed by our Worker.
            from .edge import observe
            raw = request.headers.get("Range", "").strip()
            bounds = _range_bounds(raw, asset.byte_size) if raw else (0, asset.byte_size - 1)
            if (bounds and observe(anchor, asset, download_mode, bounds[1] - bounds[0] + 1, selected=True)
                    and request.resolver_match.url_name == "asset-edge-file"
                    and request.headers.get("X-STL-Edge") == "probe-v1"):
                response = HttpResponse(content_type="application/pdf")
                response["X-STL-Size"] = str(asset.byte_size)
                response["X-STL-Ready"] = asset.sha256
                disposition = content_disposition_header(
                    bool(download_mode), asset.edition.canonical_filename or Path(asset.file.name).name
                )
                if disposition:
                    response["Content-Disposition"] = disposition
                return _asset_file_headers(response, sha256=asset.sha256, access_status=access_status)
        try:
            path = Path(asset.file.path)
        except (NotImplementedError, ValueError):
            return Response({"detail": "本地阅读副本不可用。"}, status=404)
        if not path.is_file():
            return Response({"detail": "本地阅读副本不存在。"}, status=404)

        filename = asset.edition.canonical_filename or path.name
        as_attachment = bool(download_mode)
        if (
            settings.X_ACCEL_REDIRECT_ENABLED
            and request.headers.get("X-Use-X-Accel") == "1"
        ):
            response = _x_accel_response(
                path,
                filename=filename,
                as_attachment=as_attachment,
                sha256=asset.sha256,
                access_status=access_status,
            )
            if response is None:
                return Response({"detail": "本地阅读副本路径不在允许目录内。"}, status=503)
            # Some Mac gateways can stat network volumes but block on static file opens.
            # Stream through the existing Range handler after the same proxy and path checks.
            if not settings.PROXY_STREAM_LIBRARY_FILES:
                return response
        elif settings.PUBLIC_DEPLOYMENT_MODE:
            return Response(
                {"detail": "公网文件请求必须经过受信任的文件代理。"},
                status=503,
            )
        disposition = content_disposition_header(as_attachment, filename)
        size = path.stat().st_size
        range_value = request.headers.get("Range", "").strip()
        if not range_value:
            response = FileResponse(
                path.open("rb"),
                content_type="application/pdf",
                as_attachment=as_attachment,
                filename=filename,
            )
            response["Content-Length"] = str(size)
            return _asset_file_headers(
                response,
                sha256=asset.sha256,
                access_status=access_status,
            )

        bounds = _range_bounds(range_value, size)
        if bounds is None:
            response = Response(status=416)
            response["Content-Range"] = f"bytes */{size}"
            response["Accept-Ranges"] = "bytes"
            return response
        start, end = bounds
        response = StreamingHttpResponse(
            _file_chunk_iterator(path, start, end - start + 1),
            status=206,
            content_type="application/pdf",
        )
        response["Content-Range"] = f"bytes {start}-{end}/{size}"
        response["Content-Length"] = str(end - start + 1)
        if disposition:
            response["Content-Disposition"] = disposition
        return _asset_file_headers(
            response,
            sha256=asset.sha256,
            access_status=access_status,
        )


class AdminAssetPreviewView(AssetFileView):
    """Serve one current normalized PDF to authenticated back-office staff.

    This endpoint deliberately bypasses only the publication-state filter. It
    keeps the existing file-path, X-Accel and Range safeguards, and forces
    private no-store caching so draft assets never enter a shared cache.
    """

    permission_classes = [CanViewEvidence]

    def _local_file_available(self) -> bool:
        return True

    def _resolve_file_assets(self, request, asset_id) -> tuple[Asset, Asset, str]:
        asset = get_object_or_404(
            Asset.objects.select_related("edition__work"),
            pk=asset_id,
            kind=Asset.Kind.NORMALIZED,
            status=Asset.Status.READY,
            is_current=True,
        )
        return asset, asset, _download_mode(request)

    def _response_access_status(self, anchor: Asset) -> str:
        return Asset.AccessStatus.PRIVATE


class CloudProviderListView(generics.ListCreateAPIView):
    permission_classes = [CanConfigureProviders]
    serializer_class = CloudProviderSerializer
    queryset = CloudProvider.objects.all().order_by("-is_default", "name")

    def perform_create(self, serializer):
        if serializer.validated_data.get("credential_reference") and not is_library_owner(self.request.user):
            raise PermissionDenied("只有 System Owner 可以设置 Provider credential alias。")
        serializer.save()


class CloudProviderDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = CloudProviderSerializer
    queryset = CloudProvider.objects.all()

    def get_permissions(self):
        permission = CanManageProviders if self.request.method == "DELETE" else CanConfigureProviders
        return [permission()]

    def perform_update(self, serializer):
        requested = serializer.validated_data.get(
            "credential_reference",
            serializer.instance.credential_reference,
        )
        if requested != serializer.instance.credential_reference and not is_library_owner(self.request.user):
            raise PermissionDenied("只有 System Owner 可以修改 Provider credential alias。")
        serializer.save()


class CloudUsageListView(generics.ListCreateAPIView):
    permission_classes = [CanConfigureProviders]
    serializer_class = CloudUsageSnapshotSerializer

    def get_queryset(self):
        return CloudUsageSnapshot.objects.filter(
            provider_id=self.kwargs["provider_id"],
        ).order_by("-period", "-created_at")

    def perform_create(self, serializer):
        provider = get_object_or_404(CloudProvider, pk=self.kwargs["provider_id"])
        previous = provider.usage_snapshots.filter(
            period=serializer.validated_data["period"],
        ).order_by("-created_at").first()
        snapshot = serializer.save(provider=provider)
        try:
            policy = provider.budget_policy
        except CloudBudgetPolicy.DoesNotExist:
            return
        if not policy.monthly_budget or not policy.notification_emails:
            return
        threshold = policy.monthly_budget * policy.warning_ratio
        previous_cost = previous.estimated_cost if previous else 0
        if previous_cost < threshold <= snapshot.estimated_cost:
            send_mail(
                f"{provider.name} 云端费用告警",
                (
                    f"{snapshot.period} 估算费用已达到 {snapshot.estimated_cost}，"
                    f"月度预算为 {policy.monthly_budget}。请登录书库后台检查流量和发布设置。"
                ),
                None,
                policy.notification_emails,
                fail_silently=True,
            )


class BackupJobListView(generics.ListCreateAPIView):
    permission_classes = [CanRunBackup]
    serializer_class = BackupJobSerializer
    queryset = BackupJob.objects.all().order_by("-created_at")

    def perform_create(self, serializer):
        destination = Path(serializer.validated_data["destination_path"]).resolve()
        allowed_root = settings.NAS_BACKUP_ROOT.resolve()
        if allowed_root != destination and allowed_root not in destination.parents:
            from rest_framework.exceptions import ValidationError

            raise ValidationError({"destination_path": "备份目录必须位于配置的 NAS 备份根目录内。"})
        job = serializer.save(requested_by=self.request.user)
        from .tasks import enqueue_backup_archive

        transaction.on_commit(lambda: enqueue_backup_archive(job.id))
