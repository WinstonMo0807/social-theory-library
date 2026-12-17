"""A read-only triage of the current operator's own upload records. No retries here."""
from django.db.models import Count, Q
from common.capabilities import has_capability, Capability
from rest_framework.exceptions import PermissionDenied


def progress(row):
    if row.status=="published":
        return "已上架","如有后续任务，请查看处理记录。"
    if row.status=="withdrawn":
        return "已下架","先核对原版本和撤回记录。"
    if row.staging_status in {"import_failed","expired","aborted"}:
        return "传输待处理",("R2 已收到文件，导入未完成。请从原收件记录继续。"
                         if row.staging_status=="import_failed" else "传输已结束，请先检查原请求的收件结果。")
    if row.staging_status=="uploading":
        return "正在上传",f"已确认 {len(row.staging_parts or [])} / {row.staging_total_parts} 个分片。请在原上传任务继续。"
    if row.staging_status in {"uploaded","importing"}:
        return "等待导入" if row.staging_status=="uploaded" else "正在导入","R2 已收到文件，正在等待本机存储确认，不必重传。"
    if row.status=="failed" or row.dispatch_status=="failed":
        return "处理失败","请先看失败原因，再从处理记录重试。"
    if row.status=="needs_review":
        return "待核对","请检查原件、版本与识别结果。"
    if row.status=="ready":
        return "待上架","请核对文件与阅读权限，再看发布预览。"
    return row.get_status_display(), ("已导入本机。" if row.staging_imported_at else "")+row.get_dispatch_status_display()+"。"


def workload(actor,data):
    from ingestion.intake_confirmation import item_rows
    if not has_capability(actor,Capability.UPLOAD):
        raise PermissionDenied("当前账户不能查看收件记录。")
    rows=item_rows().filter(batch__created_by=actor)
    if data.get("batch"):
        rows=rows.filter(batch_id=data["batch"])
    if data["command"]:
        rows=rows.filter(Q(source_filename__icontains=data["command"])|Q(edition__work__title__icontains=data["command"]))
    if data["cause"]:
        rows=rows.filter(Q(error_code=data["cause"])|Q(error_code="",staging_error_code=data["cause"]))
    failures=Q(status="failed")|Q(dispatch_status="failed")|Q(staging_status__in=["expired","import_failed","aborted"])
    active=~Q(status__in=["published","withdrawn"])
    groups=[("处理失败",active&failures),("待核对",Q(status="needs_review")&~failures),
            ("可继续",active&~failures&~Q(status__in=["ready","needs_review"])),
            ("待上架",Q(status="ready")&~failures),("已上架或下架",~active)]
    page=data["group_index"]
    counts=rows.aggregate(**{str(i):Count("pk",filter=q) for i,(_,q) in enumerate(groups)})
    if page is None:
        page=next((n for n in range(len(groups)) if counts[str(n)]),0)
    subset=rows.filter(groups[page][1])
    repeated=rows.exclude(sha256="").values("sha256").annotate(n=Count("pk")).filter(n__gt=1)
    from django.db.models import Case, When, F, CharField
    reasons=(subset.annotate(cause=Case(When(error_code="",then=F("staging_error_code")),
                                        default=F("error_code"),output_field=CharField()))
             .exclude(cause="").values("cause").annotate(n=Count("pk")).order_by("-n","cause")[:6])
    offset=min(data["offset"], max(0,counts[str(page)]-1)//10*10)
    listed=list(subset.order_by("error_code","-updated_at","pk")[offset:offset+10])
    hashes={i.sha256 for i in listed if i.sha256}
    duplicates={d["sha256"]:d["n"] for d in repeated.filter(sha256__in=hashes)}
    from ingestion.models import ProcessingJob
    from django.utils import timezone
    from django.conf import settings
    recent={}
    if listed and has_capability(actor,Capability.VIEW_SYSTEM_STATUS):
        for job in ProcessingJob.objects.filter(upload_item__in=listed).order_by("upload_item_id","-updated_at").only(
                "upload_item_id","job_type","heartbeat_at","status","updated_at"):
            recent.setdefault(job.upload_item_id,job)
    items=[]
    for row in listed:
        label,advice=progress(row)
        if row.sha256 in duplicates:
            advice=f"有 {duplicates[row.sha256]} 项原件相同。"+advice
        job=recent.get(row.pk)
        if job:
            advice+=job.get_job_type_display()+" · "+job.get_status_display()+"。"
            if job.status=="running":
                heartbeat=job.heartbeat_at or job.updated_at
                if (timezone.now()-heartbeat).total_seconds()>settings.INGESTION_STAGE_STALLED_SECONDS:
                    advice+="处理状态已久未更新，请先查看任务记录，避免重复提交。"
        url=f"/admin/intake/{row.pk}"
        if row.edition_id and row.status in {"ready","published","withdrawn"}:
            url=f"/admin/library/works/{row.edition.work_id}?edition={row.edition_id}"
        items.append({"id":str(row.pk),"label":label,"title":row.edition.work.title if row.edition_id else row.source_filename,
                      "detail":advice,"url":url,"batch":str(row.batch_id),"updated":row.updated_at.isoformat()})
    return {"offset":offset,"groups":[{"label":label,"count":counts[str(i)]} for i,(label,_) in enumerate(groups)],
            "active":page,"items":items,"duplicates":repeated.count(),
            "causes":[{"code":r["cause"],"total":r["n"]} for r in reasons]}
