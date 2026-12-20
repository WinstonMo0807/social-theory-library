"""Build the same site's public views and the minimum enrolled private records."""
import base64
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Count, Max, Prefetch

from accounts.serializers import UserSerializer
from catalog.models import Asset, Page, TextBlock
from catalog.services.admin_workspace import build_admin_workspace
from catalog.services.field_locks import scoped_locks
from catalog.services.publication_eligibility import active_document_q
from catalog.services.workspace_edits import workspace_edit_version
from catalog.views import PublicAssetManifestView, PublicPageContentView
from common.capabilities import Capability, has_capability
from reading.models import Annotation, Bookmark, ReadingProgress, ReadingHistory, SavedItem
from reading.privacy import retention_enabled
from reading.services import readable_assets_for_user

from .continuity import require, EDITOR_FIELDS
from .continuity_login import reader_login, login_stamp, seal_login
from .continuity_snapshot import prepare_shelf
from .edge import eligible


def encode(value):
    return json.dumps(value, cls=DjangoJSONEncoder, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


def _snapshot_fields(data):
    """Omit volatile server checks, without stripping stored revision timestamps."""
    if isinstance(data, dict):
        return {k:_snapshot_fields(v) for k,v in data.items()
                if k not in ("evaluated_at", "runtime_observation")}
    if isinstance(data, (list, tuple)):
        return [_snapshot_fields(v) for v in data]
    return data


def catalogue_stamp():
    # Keep private drafts and routine background job counters out of public rebuilds.
    stamps = {}
    for name in ("CatalogPublicationRevision", "ScholarProfile", "Topic", "KnowledgeNode", "KnowledgeRelation",
                 "RecommendationIssue", "RecommendationIssueItem", "RecommendationItem", "RecommendationOverride",
                 "RecommendationSnapshot", "ReadingPath", "ReadingPathStage", "ReadingPathItem",
                 "AboutPageBlock", "Person", "Work", "Edition", "Asset", "Contribution",
                 "KnowledgePublicationEvent", "Discipline", "Subdiscipline", "SiteSetting", "MediaAsset",
                 "MediaRendition", "CatalogPublicationMedia", "ScholarRelation", "WorkNodeRelation",
                 "PersonNodeRelation", "WorkTopicRelation", "PersonTopicRelation", "TheoryTimelineEvent"):
        model = apps.all_models["catalog"].get(name.lower())
        if model and any(f.name == "updated_at" for f in model._meta.fields):
            stamps[name] = model.objects.aggregate(n=Count("pk"), last=Max("updated_at"))
    # The active publication revision owns the visible title. Editing the
    # underlying Work alone does not withdraw a published revision.
    return digest(stamps), digest({name:v for name,v in stamps.items() if name!="Work"})


def selection(config):
    ids = config["actors"]
    require(isinstance(ids, list) and all(type(n) is int and n > 0 for n in ids))
    users = list(get_user_model().objects.filter(pk__in=ids, is_active=True).order_by("pk"))
    assets = Asset.objects.filter(active_document_q(asset_prefix=""), kind="normalized", is_current=True,
        access_status__in=["public","registered"], status="ready", validation_status="valid").select_related(
        "edition__work", "edition__active_catalog_revision__document_revision").order_by("id")
    if config["assets"] != "published":
        require(isinstance(config["assets"], list))
        assets = assets.filter(pk__in=config["assets"])
    assets = {str(a.pk): a for a in assets if a.edition.active_catalog_revision.reader_asset_id == a.pk
              and a.edition.active_catalog_revision.document_revision.asset_id == a.pk
              and a.edition.active_catalog_revision.document_revision.source_checksum == a.sha256
              and a.edition.reader_rendition_policy != "ocr" and eligible(a, a)}
    actors, logins, locks = {}, {}, {}
    for user in users:
        profile = UserSerializer(user).data
        summary = {k: profile[k] for k in ("id", "role", "access_level", "display_name", "capabilities")}
        summary["generation"] = user.token_version
        readable = readable_assets_for_user(user).filter(pk__in=assets).order_by("pk").values_list("pk", flat=True)
        rule = {"profile": summary, "generation": user.token_version,
                "history": int(retention_enabled(user, "reading_history")),
                "note": int(retention_enabled(user, "personal_notes")),
                "edit": int(has_capability(user, Capability.EDIT_METADATA) and
                            has_capability(user, Capability.ACCESS_BACK_OFFICE)),
                "assets": [str(i) for i in readable]}
        if rule["edit"]:
            for aid in rule["assets"]:
                if aid not in locks:
                    locks[aid] = list(scoped_locks(assets[aid].edition).order_by("pk").values_list(
                        "id","field_name","updated_at"))
            rule["lock_stamp"] = digest([locks[k] for k in rule["assets"]])
        login = reader_login(user, config)
        rule["policy"] = digest([rule, login_stamp(login) if login else None])
        if login:
            logins[str(user.pk)] = seal_login(login,str(user.pk),rule["policy"])
        actors[str(user.pk)] = rule
    versions = {k: [a.sha256, str(a.edition.active_catalog_revision_id),
                    str(a.edition.active_catalog_revision.document_revision_id), a.access_status,
                    workspace_edit_version(a.edition)] for k,a in assets.items()}
    contents = [model.objects.filter(asset_id__in=assets, user_id__in=ids).aggregate(n=Count("pk"), last=Max("updated_at"))
                for model in (Annotation, Bookmark, ReadingProgress, ReadingHistory)]
    contents.append(SavedItem.objects.filter(user_id__in=ids, work_id__in=[a.edition.work_id for a in assets.values()])
                    .aggregate(n=Count("pk"), last=Max("updated_at")))
    public, visibility = catalogue_stamp()
    pages = [model.objects.filter(**{lookup: assets}).aggregate(n=Count("pk"), last=Max("updated_at"))
             for model,lookup in [(Page, "asset_id__in"), (TextBlock, "page__asset_id__in")]]
    return SimpleNamespace(users=users, assets=assets, actors=actors, logins=logins, public=public, visibility=visibility,
                           private=digest([actors,versions,contents,pages]), pages=digest(pages))


class Objects:
    """Files live in a private scratch directory outside both the source tree and the web build."""
    def __init__(self, folder):
        self.folder = Path(folder)
        self.files = {}
        self.pdfs = {}
        self.history = {}
        self.readers = {}
        self.reused = {}

    def add(self, data):
        raw = data if isinstance(data, bytes) else encode(data)
        key = sha256(raw).hexdigest()
        target = self.folder / key
        if key not in self.files:
            target.write_bytes(raw)
            self.files[key] = target
        return key

    def public_files(self, folder):
        inventory = json.loads((folder / "inventory.json").read_bytes())
        require(all(k in inventory for k in ("/render/", "/render/home", "/render/library", "/works.json")))
        for uri,item in inventory.items():
            key = item["hash"]
            require(uri.startswith(("/render/", "/api/catalog/", "/works.json")) and
                    len(key) == 64 and all(c in "0123456789abcdef" for c in key))
            source = folder / key
            require(source.is_file() and not source.is_symlink() and sha256(source.read_bytes()).hexdigest() == key)
            self.files[key] = source
        return inventory

    def reader_source(self, asset, stamp, cached):
        # Do not use a staff member's wider visibility when generating a shared manifest.
        aid = str(asset.pk)
        self.pdfs[asset.sha256] = asset
        doc = asset.edition.active_catalog_revision.document_revision_id
        stamp = digest([stamp, aid, doc, asset.sha256, asset.access_status, asset.page_count])
        if cached and cached["stamp"] == stamp:
            self.readers[aid] = cached
            self.reused.update(cached["objects"])
            return cached["source"]
        reader = SimpleNamespace(is_authenticated=True,is_staff=False,role="reader")
        request = SimpleNamespace(user=reader, build_absolute_uri=lambda url:url)
        manifest = PublicAssetManifestView().get(request, asset.pk).data
        require(manifest["document_revision_id"] == str(doc) and manifest["page_count"] == asset.page_count)
        source = {"document":str(doc), "asset":str(asset.pk), "sha":asset.sha256, "size":asset.byte_size,
                  "entry":{"id":str(asset.pk), "sha256":asset.sha256, "page_count":asset.page_count,
                           "access_status":asset.access_status}, "manifest":manifest, "pages":[], "packs":[]}
        visible = TextBlock.objects.exclude(block_type__in=["header","footer"])
        pages = asset.pages.order_by("index").prefetch_related(Prefetch("blocks", queryset=visible, to_attr="visible_blocks"))
        pack, length = {}, 0
        for page in pages.iterator(chunk_size=32):
            require(page.index == len(source["pages"])+1)
            content = PublicPageContentView.page_data(page, doc)
            size = len(encode(content))
            require(size <= 4_000_000)
            if pack and (length+size > 512_000 or len(pack)>=32):
                source["packs"].extend([self.add(pack)]*len(pack))
                pack, length = {}, 0
            pack[page.index] = content
            length += size
            source["pages"].append(str(page.pk))
        require(len(source["pages"]) == asset.page_count and pack)
        source["packs"].extend([self.add(pack)]*len(pack))
        key = self.add(source)
        self.readers[aid] = {"stamp":stamp, "source":key,
            "objects":{k:self.files[k].stat().st_size for k in {key,*source["packs"]}}}
        return key

    def build(self, selected, key, previous, stamp, readers):
        grants, sources = [], {}
        for user in selected.users:
            actor = str(user.pk)
            rule = selected.actors[actor]
            if not rule["assets"]:
                continue
            history = prepare_shelf(user,rule,selected.assets,key,previous.get(actor))
            if "sealed" in history:
                require(self.add(base64.b64decode(history.pop("sealed"))) == history["hash"])
            self.history[actor] = history
            for aid in rule["assets"]:
                asset = selected.assets[aid]
                edition = asset.edition
                if aid not in sources:
                    sources[aid] = self.reader_source(asset, [stamp,selected.pages], readers.get(aid))
                row = {"actor":actor, "asset":aid, "document":str(edition.active_catalog_revision.document_revision_id),
                       "work":str(edition.work_id), "edition":str(edition.pk), "source":sources[aid],
                       "edit":rule["edit"], "note":rule["note"]}
                if rule["edit"]:
                    workspace = build_admin_workspace(edition, user=user, mode="maintenance")
                    workspace["editing"]["offline_fields"] = EDITOR_FIELDS
                    require(workspace["editing"]["edit_version"] == workspace_edit_version(edition))
                    # The two availability fields share this object. Live probe times would
                    # create a new blob at every retry and don't describe the offline service.
                    availability = workspace["availability"]
                    availability.pop("generated_at", None)
                    for capability in availability["capabilities"]:
                        capability["runtime_verified"] = False
                    row["workspace"] = self.add(_snapshot_fields(workspace))
                grants.append(row)
        # Keep the encrypted history pointer on the account. A progress update should
        # change one D1 row regardless of the number of titles in the collection.
        users = {actor:{"profile":rule["profile"], "generation":rule["generation"],
                        "policy":rule["policy"], "shelf":self.history.get(actor,{}).get("hash")}
                 for actor,rule in selected.actors.items()}
        return {"users": users, "grants": grants, "logins": selected.logins}
