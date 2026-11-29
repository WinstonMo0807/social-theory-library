"""Response-only contracts for existing public catalog/reader producers.

These describe their actual dictionaries; they do not add routes or change
visibility. Flexible historical geometry and provenance remain explicit JSON.
"""
from rest_framework import serializers

from catalog.models import Page


class PublicEntityLinkSerializer(serializers.Serializer):
    id = serializers.UUIDField(allow_null=True)
    name = serializers.CharField(allow_blank=True)
    slug = serializers.CharField(allow_blank=True)


class PublishedNodeRelationSerializer(PublicEntityLinkSerializer):
    node_type = serializers.CharField()
    foreign_name = serializers.CharField(allow_blank=True)
    summary = serializers.CharField(allow_blank=True)
    relation_label = serializers.CharField(allow_blank=True)


class PublishedScholarNodeRelationSerializer(PublishedNodeRelationSerializer):
    is_representative = serializers.BooleanField()
    relation_source = serializers.ChoiceField(choices=("person_relation", "published_work_relation"))


class PublicClassificationLinkSerializer(PublicEntityLinkSerializer):
    is_primary = serializers.BooleanField()


class PublicJournalContentSerializer(serializers.Serializer):
    id = serializers.UUIDField(allow_null=True, required=False)
    article_work_id = serializers.UUIDField(allow_null=True, required=False)
    title = serializers.CharField()
    author_display = serializers.CharField(allow_blank=True)
    page_range = serializers.CharField(allow_blank=True)
    position = serializers.IntegerField()
    article_href = serializers.CharField(allow_blank=True)


class PublicPersonSnapshotSerializer(serializers.Serializer):
    # Older snapshots may contain only identity and a display name.
    id = serializers.UUIDField(allow_null=True)
    preferred_name = serializers.CharField(allow_blank=True)
    original_name = serializers.CharField(required=False, allow_blank=True)
    aliases = serializers.ListField(child=serializers.CharField(), required=False)
    authority_status = serializers.CharField(required=False)
    birth_year = serializers.IntegerField(required=False, allow_null=True)
    death_year = serializers.IntegerField(required=False, allow_null=True)
    biography = serializers.CharField(required=False, allow_blank=True)
    portrait = serializers.CharField(required=False, allow_blank=True)
    portrait_media = serializers.JSONField(required=False, allow_null=True, help_text="Historical snapshot media is retained as JSON.")
    scholar_slug = serializers.CharField(required=False, allow_null=True, allow_blank=True)


from catalog.contribution_serializers import PublicContributionScopeSerializer


class PublicContributionSnapshotSerializer(serializers.Serializer):
    scope = PublicContributionScopeSerializer()
    role = serializers.CharField()
    order = serializers.IntegerField()
    person = PublicPersonSnapshotSerializer()


class PublicOutlineItemSerializer(serializers.Serializer):
    id = serializers.UUIDField(required=False)
    parent_id = serializers.UUIDField(required=False, allow_null=True)
    position = serializers.IntegerField(required=False)
    level = serializers.IntegerField(required=False)
    title = serializers.CharField(required=False)
    pdf_page = serializers.IntegerField(required=False)
    pdf_position = serializers.ListField(child=serializers.FloatField(), required=False)
    coordinate_unit = serializers.CharField(required=False)
    coordinate_space = serializers.CharField(required=False)
    source_locator = serializers.JSONField(required=False)
    page_geometry = serializers.JSONField(required=False)
    normalized_position = serializers.ListField(child=serializers.FloatField(), required=False)
    precision = serializers.CharField(required=False)
    source = serializers.CharField(required=False)
    calibration_status = serializers.CharField(required=False)
    outline_revision_id = serializers.UUIDField(required=False)
    index = serializers.IntegerField()
    file_page_index = serializers.IntegerField(required=False)
    printed_label = serializers.CharField(allow_blank=True)
    chapter_title = serializers.CharField(allow_blank=True)


class PublicTheoryAssociationNodeSerializer(PublicEntityLinkSerializer):
    id = serializers.UUIDField()
    foreign_name = serializers.CharField(allow_blank=True)
    type = serializers.CharField()


class PublicTheoryAssociationEvidenceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    page_number = serializers.IntegerField()
    page_end = serializers.IntegerField(allow_null=True)
    printed_page_label = serializers.CharField(allow_blank=True)
    quote = serializers.CharField(allow_blank=True)
    reader_href = serializers.CharField()


class PublicTheoryAssociationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    node = PublicTheoryAssociationNodeSerializer()
    role = serializers.CharField()
    role_label = serializers.CharField()
    strength = serializers.CharField()
    evidence = PublicTheoryAssociationEvidenceSerializer(many=True)


class ReaderRelatedLinkSerializer(serializers.Serializer):
    name = serializers.CharField(allow_blank=True)
    slug = serializers.CharField(allow_blank=True)


class ReaderRelatedScholarSerializer(ReaderRelatedLinkSerializer):
    slug = serializers.CharField(allow_null=True, allow_blank=True)
    years = serializers.CharField(allow_blank=True)
    portrait = serializers.CharField(allow_blank=True)


class ReaderManifestBaseSerializer(serializers.Serializer):
    asset_id = serializers.UUIDField()
    edition_id = serializers.UUIDField()
    document_revision_id = serializers.UUIDField(allow_null=True)
    page_count = serializers.IntegerField()
    publication_status = serializers.CharField()
    ocr_status = serializers.CharField()
    semantic_index_status = serializers.CharField()
    page_label_status = serializers.CharField()
    reader_rendition_policy = serializers.CharField()
    outline = PublicOutlineItemSerializer(many=True)
    related_scholars = ReaderRelatedScholarSerializer(many=True)
    related_theories = ReaderRelatedLinkSerializer(many=True)
    related_topics = ReaderRelatedLinkSerializer(many=True)


class ReaderLocatorSerializer(serializers.Serializer):
    normalized_bbox = serializers.ListField(child=serializers.FloatField(),
        help_text="[x0,y0,x1,y1] in displayed cropped/rotated page fractions, or [] when coordinates are unknown.")
    geometry_status = serializers.CharField(help_text="validated only proves the coordinate transform; otherwise unknown.")


class ReaderTextBlockSerializer(ReaderLocatorSerializer):
    id = serializers.UUIDField()
    order = serializers.IntegerField()
    type = serializers.CharField()
    text = serializers.CharField(allow_blank=True)
    bbox = serializers.JSONField(help_text="Existing geometric JSON, not restricted to an invented coordinate shape.")
    confidence = serializers.FloatField()


class ReaderPageContentSerializer(serializers.Serializer):
    asset_id = serializers.UUIDField()
    document_revision_id = serializers.UUIDField(allow_null=True)
    page_id = serializers.UUIDField()
    page_index = serializers.IntegerField()
    file_page_index = serializers.IntegerField()
    printed_label = serializers.CharField(allow_blank=True)
    printed_labels = serializers.ListField(child=serializers.CharField(), required=False)
    printed_label_precision = serializers.ChoiceField(choices=["spread", "page", "unknown"], required=False)
    citation_page_label = serializers.CharField()
    label_source = serializers.CharField()
    label_confidence = serializers.FloatField()
    chapter_title = serializers.CharField(allow_blank=True)
    text_available = serializers.BooleanField()
    text_source = serializers.ChoiceField(choices=Page.TextSource.choices)
    width = serializers.FloatField()
    height = serializers.FloatField()
    geometry = serializers.JSONField(help_text="Versioned extraction coordinates, or {} for unknown historical units.")
    text = serializers.CharField(allow_blank=True)
    blocks = ReaderTextBlockSerializer(many=True)


class ReaderAssetAccessSerializer(serializers.Serializer):
    url = serializers.CharField()
    download_url = serializers.CharField()
    original_download_url = serializers.CharField()
    download_rendition = serializers.CharField()
    source = serializers.CharField()
    expires_in = serializers.IntegerField(allow_null=True)
    supports_range = serializers.BooleanField()
    download_filename = serializers.CharField(allow_blank=True)
    edition_id = serializers.UUIDField()
    requested_asset_id = serializers.UUIDField()
    served_asset_id = serializers.UUIDField()
    source_artifact_id = serializers.UUIDField(allow_null=True)
    rendition = serializers.CharField()
    reader_rendition_policy = serializers.CharField()
    reader_fallback_reason = serializers.CharField(allow_blank=True)
    sha256 = serializers.CharField()
    page_count = serializers.IntegerField()
    ocr_status = serializers.CharField()
    ocr_text_available = serializers.BooleanField()
    page_label_status = serializers.CharField()
    semantic_index_status = serializers.CharField()


class ReaderFocusSerializer(ReaderLocatorSerializer):
    id = serializers.UUIDField()
    asset_id = serializers.UUIDField()
    document_revision_id = serializers.UUIDField()
    text_source = serializers.ChoiceField(choices=Page.TextSource.choices)
    title = serializers.CharField(allow_blank=True)
    page_index = serializers.IntegerField()
    printed_label = serializers.CharField(allow_blank=True)
    width = serializers.FloatField()
    height = serializers.FloatField()
    bbox = serializers.JSONField()
    geometry = serializers.JSONField()
    text = serializers.CharField(allow_blank=True)
    locator_kind = serializers.CharField(required=False)
    locators = serializers.ListField(child=serializers.JSONField(), required=False)


class ReaderSearchMatchSerializer(serializers.Serializer):
    page_id = serializers.UUIDField()
    page_index = serializers.IntegerField()
    printed_label = serializers.CharField(allow_blank=True)
    snippet = serializers.CharField(allow_blank=True)
    width = serializers.FloatField()
    height = serializers.FloatField()
    geometry = serializers.JSONField()
    blocks = serializers.ListField(child=serializers.JSONField())
    highlights = serializers.ListField(child=serializers.JSONField())
    rank = serializers.IntegerField()
    occurrence_count = serializers.IntegerField()


class ReaderDocumentSearchSerializer(serializers.Serializer):
    asset_id = serializers.UUIDField()
    document_revision_id = serializers.UUIDField()
    query = serializers.CharField(allow_blank=True)
    matches = ReaderSearchMatchSerializer(many=True)

class PublicClaimEvidenceEnvelopeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.CharField()
    claim_role = serializers.CharField()
    claim_role_label = serializers.CharField()
    claim_confidence = serializers.FloatField()
    source = serializers.DictField()
    text = serializers.CharField()
    locator = serializers.DictField()
    quality = serializers.DictField()
    provenance = serializers.DictField()
    reader_url = serializers.CharField()
    pdf_url = serializers.CharField()


class PublicCuratedClaimSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.CharField()
    kind_label = serializers.CharField()
    title = serializers.CharField(allow_blank=True)
    proposition = serializers.CharField()
    editorial_note = serializers.CharField(allow_blank=True)
    qualifiers = serializers.JSONField()
    position = serializers.CharField()
    evidence = PublicClaimEvidenceEnvelopeSerializer(many=True)


class PublicCuratedClaimGroupsSerializer(serializers.Serializer):
    core_viewpoint = PublicCuratedClaimSerializer(many=True)
    major_criticism = PublicCuratedClaimSerializer(many=True)
    major_response = PublicCuratedClaimSerializer(many=True)
