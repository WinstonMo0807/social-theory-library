from catalog.knowledge_merge_views import AdminKnowledgeNodeMergePreviewView, AdminKnowledgeNodeMergeRollbackView, AdminKnowledgeNodeMergeView, NodeMergeHistoryView, NodeMergeReceiptView
from catalog.theory_review_commands import TheoryReviewReceiptView
from catalog.site_publication_review import SiteReviewView
from catalog.site_history import SiteHistoryView, SiteRestoreView
from catalog.recommendation_command_views import RecommendationRefreshReceiptView
from catalog.visual_review_views import VisualReviewView, VisualReviewReceiptView, VisualReviewReferenceView
from catalog.journal_candidate_views import JournalContentsCandidatesView
from catalog.local_service_views import LocalServicesView, LocalServiceCheckView, LocalServiceHistoryView, LocalServiceReceiptView
from catalog.media_legacy_views import LegacyImageHistoryView, LegacyImageFileView
from catalog.issue_creation_views import IssueCreateView, IssueCreateReceiptView, IssueProposalPreviewView
from catalog.path_editor_views import PathSaveReceiptView, PathValidationView, PathPreviewView
from catalog.path_route_views import RouteListView, RouteDetailView, RouteReceiptView
from catalog.timeline_editor_views import TimelineSaveReceiptView, TimelineSimilarView
from catalog.topic_editor_views import TopicReceiptView, TopicOrganizationView, TopicOrganizationPreviewView
from catalog.topic_association_views import TopicAssociationChoicesView
from catalog.timeline_participant_views import TimelineEditionParticipantsView
from catalog.timeline_media_views import PublicTimelineImageView
from catalog.timeline_merge_views import TimelineMergePreviewView, TimelineMergeView, TimelineMergeRecordView, TimelineMergeHistoryView, TimelineMergeReceiptView
from catalog.scholar_work_views import ScholarWorkSelectionView
from django.urls import path
from .home_views import HomeView, WelcomeView
from .knowledge_citation_views import KnowledgeEntryCitationView
from .theory_directory_views import TheoryDirectoryView
from .parallel_views import ParallelVersionsView, ParallelSegmentsView, ParallelCandidatesView
from .page_mapping_views import AdminPageMappingWorkspaceView
from .feedback_views import AdminFeedbackDetailView, AdminFeedbackListView, PublicFeedbackView
from .outline_views import (AdminDocumentOutlineView, PublicDocumentOutlineView,
    AdminOutlineRebuildBatchView, AdminOutlineJobView)
from .content_placement_urls import urlpatterns as content_placement_urlpatterns
from .site_commands import SiteReceiptView, SiteSourcesView
from .field_assistant_commands import AssistantCommandView, AssistantReceiptView
from .curation_decision_views import CurationDecisionView, CurationDecisionReceiptView
from .manual_catalog_candidates import ManualCatalogCandidatesView
from .supporting_material_views import SupportingMaterialsView, SupportingReceiptView
from .discovery_index_views import DiscoveryIndexView
from .discovery_views import (DiscoverySearchView, DiscoverySearchFirstPageView, DiscoverySearchDetailView, DiscoverySearchExpandView,
    DiscoverySearchCancelView, DiscoverySearchContextView, DiscoverySearchRetryView, DiscoverySearchRemoveDocumentView, LegacyDiscoverySearchView)
from .curation_queue_views import CurationDraftQueueView
from .today_work_views import AdminSearchView, TodayWorkView, WorkNoticesView
from .editorial_workbench_views import IssueHistoryView, IssueSourcesView, IssueSuggestionsView, IssuePresenceView
from .editorial_assistance_views import EditorialAssistanceDetailView, EditorialAssistanceListView, EditorialAssistanceReceiptView
from .shared_curation_views import (CurationSourcesView, AdminEvidenceCurationView, PublishEvidenceCurationView,
    PublicEvidenceCurationView, PublishedEvidencePreviewView, AdminScholarRelationListView, AdminScholarRelationDetailView,
    PublishScholarRelationView, PublicScholarRelationListView, ArchiveScholarRelationView)
from .bibliographic_candidate_views import BibliographicCandidatesView, CurationWebSearchView
from .curator_avatars import PublicCuratorAvatarView, AdminCuratorAvatarView
from .editorial_issue_views import (PublicIssueListView, PublicIssueDetailView, SaveIssueReadingListView,
    AdminIssueListView, AdminIssueDetailView, AdminIssuePublishView, AdminIssueLinkView,
    AdminSiteContentView, AdminSitePublishView, AdminIssuePreviewView, AdminSitePreviewView,
    PublicEditorialMediaView, IssueItemCoverView, AdminIssueItemCoverView)
from .cover_views import EditionCoverView
from .media_workspace_views import MediaWorkspaceView, MediaWorkspaceReceiptView, MediaSourceFileView
from .media_library_views import MediaLibraryWorkspaceView, MediaLibraryReceiptView
from .object_media_workspace_views import ObjectMediaWorkspaceView, ObjectMediaReceiptView, ObjectMediaLegacyFileView
from .edition_file_views import EditionFileView
from .edition_file_workspace_views import (WorkFilesView, NewWorkEditionView, EditionFileAdoptionView,
                                          EditionFileContentView, EditionFileImpactCSVView,
                                          EditionGenerateReaderView, EditionFileRequestView, EditionFileRightsView, EditionPreparePublicFileView)
from .primary_edition_views import PrimaryEditionView
from .person_resolution_views import (
    AdminPersonSearchView, AdminPersonMergeHistoryView,
    AdminPersonDuplicateView, AdminPersonMergePreviewView, AdminPersonMergeView,
    AdminPersonMergeRecordView, AdminPersonMergeRollbackView,
)
from .person_authority_views import (AuthorityDirectoryView, AuthorityDetailView, AuthorityPreviewView, AuthorityCommandView, AuthorityReceiptView)
from .index_maintenance_views import IndexMaintenanceView, IndexMaintenanceReceiptView, IndexTermsView
from .index_query_views import IndexQueryView, IndexQueryReceiptView
from .index_knowledge_terms_views import KnowledgeTermsSourceView, KnowledgeTermsCommandView, KnowledgeTermsReceiptView
from .curation_project_views import CurationProjectView, CurationProjectDetailView, CurationProjectReceiptView, CurationProjectPeopleView, CurationProjectMaterialsView, CurationProjectSourcesView, CurationProjectPreviewView
from .scholar_commands import ScholarSaveReceiptView
from .media_views import MediaListView, MediaDetailView, MediaRenditionView, MediaRenditionFileView, MediaCollectionView
from .scholar_media_views import ScholarPortraitSelectionView, PublicPersonPortraitView
from .knowledge_media_views import KnowledgeImageSelectionView, PublicKnowledgeImageView
from .scholar_relation_commands import ScholarRelationReceiptView
from .scholar_links import ScholarLinkView, ScholarLinkReceiptView
from .node_relation_directory import NodeRelationDirectoryView
from .scholar_relation_directory import ScholarKnowledgeRelationDirectoryView
from .scholar_concept_usages import ScholarConceptUsagesView
from .node_editor_views import NodeSaveReceiptView, KnowledgeRelationReceiptView
from .media_views import WorkCoverMediaSelectionView, PublicCoverMetadataView, WorkRecommendationMediaSelectionView, PublicRecommendationMetadataView, RecommendationImageMetadataView
from .publication_command_views import PublicationPrepareView, PublicationRollbackView, PublicationHistoryView
from .knowledge_history_views import KnowledgeHistoryView
from .intelligence_views import (
    AdminAgentStagePacketView,
    AdminAgentStageResultView,
    AdminKnowledgeCompilationCommandView,
    AdminKnowledgeCompilationView,
)

from .cataloging_views import CatalogingSessionListView, CatalogingSessionDetailView, CatalogingSessionAbandonView, CatalogingCandidateDecisionView, CatalogFieldContractView
from .cataloging_views import CatalogingMetadataDecisionView, CatalogingMetadataImportView
from .manual_catalog_views import ManualCatalogView, ManualCatalogReceiptView
from .workspace_receipt_views import WorkWorkspaceReceiptView

from .knowledge_views import (
    AboutPageBlockListView,
    AdminAboutPageBlockDetailView,
    AdminAboutPageBlockListView,
    AdminDisciplineDetailView,
    AdminDisciplineListView,
    AdminKnowledgeRelationDetailView,
    AdminKnowledgeRelationListCreateView,
    AdminRecommendationListView,
    AdminRecommendationOverrideDetailView,
    AdminRecommendationOverrideListView,
    AdminRecommendationPolicyView,
    AdminRecommendationRefreshView,
    AdminRecommendationPreviewView,
    AdminSubdisciplineDetailView,
    AdminSubdisciplineListView,
    AdminTheoryTimelineDetailView,
    AdminTheoryTimelineListView,
    DisciplineDetailView,
    DisciplineListView,
    KnowledgeMatrixView,
    RecommendationListView,
    SubdisciplineDetailView,
    SubdisciplineListView,
    TheoryGraphView,
    TheoryTimelineListView,
)
from .lifecycle_views import AdminEntityLifecycleView
from .recycle_views import AdminRecycleView, AdminRecycleDetailView, AdminRecycleRelatedView, AdminRecoveryReceiptView
from .topic_merge_views import AdminTopicMergePreviewView, AdminTopicMergeView
from .knowledge_publication_views import AdminKnowledgePublicationStatusView, AdminKnowledgePublicationRetryView
from .editorial_revision_views import (
    AdminEditorialRevisionDetailView,
    AdminEditorialRevisionListCreateView,
    AdminEditorialRevisionPublishView,
)
from .field_assistant_views import (
    AdminFieldAssistantAdoptView,
    AdminFieldAssistantCreateView,
    AdminFieldAssistantDuplicateView,
    AdminFieldAssistantLookupView,
    AdminFieldAssistantRejectView,
)
from .enrichment_views import (
    AdminCandidateReviewDecisionView,
    AdminCandidateReviewView,
    AdminFieldEnrichmentCandidateDetailView,
    AdminFieldEnrichmentDecisionView,
    AdminFieldEnrichmentPolicyView,
    AdminFieldEnrichmentView,
    AdminNewAuthorityCandidateView,
)
from .backoffice_views import (
    AdminFunctionalHealthView,
    AdminIntakeWorkspaceView,
    AdminKnowledgeWorkspaceView,
    AdminKnowledgeObjectPreviewView,
    AdminPromptRegistryView,
    AdminProjectionRefreshView,
    AdminProjectionStatusView,
    AdminQueryLexiconTermInspectorView,
    AdminQueryLexiconWorkspaceView,
    AdminSystemStatusView,
    AdminWorkPagePreviewView,
)
from .curation_views import (
    WorkClaimCandidateDecisionView,
    WorkCurationSummaryView,
    WorkReadingPathPlacementDetailView,
    WorkReadingPathPlacementListView,
    WorkRecommendationOverrideView,
)
from .workflow_views import (
    IntakeWorkflowSectionView,
    WorkflowQueueView,
    WorkLibraryListView,
    WorkMaintenancePublicationView,
    WorkMaintenanceSectionView,
    WorkWorkspaceEditsView,
    WorkMaintenanceWorkspaceView,
)
from .workflow_suggestion_views import (
    IntakeWorkflowSuggestionView,
    MaintenanceWorkflowSuggestionView,
    ResearchCandidateVerifyView,
    ResearchLeadVerifyView,
    WorkflowSuggestionPolicyView,
)
from .viewpoint_views import ViewpointSearchView
from .research_views import (
    IntakeResearchView,
    ResearchContractView,
    ResearchEntityDecisionView,
    ResearchEntityDiscoveryView,
    ResearchGeneratedCandidateDecisionView,
    ResearchRunDetailView,
    WorkResearchView,
)
from .research_source_views import AdminResearchSourceRegistryView
from .provider_secret_views import AdminProviderSecretView
from .search_evaluation_views import (
    ClaimBenchmarkAnnotationListCreateView,
    ClaimBenchmarkJudgmentDetailView,
    ClaimBenchmarkJudgmentListCreateView,
    SearchEvaluationRunDetailView,
    SearchEvaluationRunListCreateView,
    SearchEvaluationQueryListCreateView,
    SearchEvaluationSetDetailView,
    SearchEvaluationSetListCreateView,
)
from .views import (
    AdminAuthoritySuggestionView,
    AdminScholarDetailView,
    AdminScholarListView,
    AdminPageMappingView,
    AdminReaderRenditionPolicyView,
    AdminUsageAnalyticsView,
    AdminCoverCandidateListView,
    AdminCoverCandidateSelectView,
    AdminCoverCandidateThumbnailView,
    AdminWorkRecommendationImageView,
    AdminTheorySchoolDetailView,
    AdminTheorySchoolListView,
    AdminTopicDetailView,
    AdminTopicListView,
    CitationView,
    CleanCopyView,
    DocumentSearchView,
    GlobalSearchView,
    HotSearchView,
    OcrRuntimeSettingsView,
    PassageFocusView,
    PublicWorkCoverView,
    PublicWorkRecommendationImageView,
    PublicAssetManifestView,
    PublicPageContentView,
    PublicUsageEventView,
    ReaderSubmissionSettingsView,
    ScholarDetailView,
    ScholarListView,
    SemanticRuntimeSettingsView,
    SemanticIndexAdminView,
    SemanticIndexTestQueryView,
    SemanticSearchFeedbackView,
    SemanticSearchView,
    SiteConfigView,
    SiteStatsView,
    TheorySchoolDetailView,
    TheorySchoolListView,
    TopicDetailView,
    TopicListView,
    WorkDetailView,
    WorkListView,
)
from .theory_system_views import (
    AdminEvidenceDetailView,
    AdminEvidenceListView,
    AdminKnowledgeNodeDetailView,
    AdminKnowledgeNodeListView,
    AdminKnowledgeNodeVersionListView,
    AdminKnowledgeRelationDetailView as AdminNormalizedRelationDetailView,
    AdminKnowledgeRelationListView as AdminNormalizedRelationListView,
    AdminKnowledgeRelationVersionListView,
    AdminReadingPathDetailView,
    AdminReadingPathListView,
    AdminTheoryReviewActionView,
    AdminTheoryReviewTaskDetailView,
    AdminTheoryReviewTaskListView,
    AdminWorkNodeRelationDetailView,
    AdminWorkNodeRelationListView,
    KnowledgeNodeDetailView,
    KnowledgeNodeListView,
    LocalTheoryGraphView,
    NormalizedTimelineListView,
    NormalizedTimelineDetailView,
    PublicEvidenceFocusView,
    ReadingPathDetailView,
    ReadingPathListView,
    TheoryDisciplineDetailView,
    TheorySystemOverviewView,
)

from .intelligent import IntelligentView
from .intelligent_views import ReviewView
from .intelligent_tasks import TaskView

urlpatterns = [
    path("admin/intelligent/tasks/", TaskView.as_view(), name="stl-intelligent-tasks"),
    path("admin/intelligent/", ReviewView.as_view(), name="stl-intelligent-review"),
    path("admin/editions/<uuid:edition_id>/intelligent/", IntelligentView.as_view(), name="stl-intelligent"),
    path("admin/knowledge-compilations/<uuid:subscription_id>/", AdminKnowledgeCompilationView.as_view(), name="admin-knowledge-compilation"),
    path("admin/knowledge-compilations/<uuid:subscription_id>/commands/", AdminKnowledgeCompilationCommandView.as_view(), name="admin-knowledge-compilation-command"),
    path("admin/intelligence/artifacts/<uuid:artifact_id>/packet/", AdminAgentStagePacketView.as_view(), name="admin-agent-stage-packet"),
    path("admin/intelligence/artifacts/<uuid:artifact_id>/result/", AdminAgentStageResultView.as_view(), name="admin-agent-stage-result"),
    path("admin/visual-review/", VisualReviewView.as_view(), name="admin-visual-review"),
    path("admin/visual-review/commands/<uuid:request_id>/", VisualReviewReceiptView.as_view(), name="admin-visual-review-receipt"),
    path("admin/editions/<uuid:edition_id>/field-decisions/", AssistantCommandView.as_view(), name="field-assistant-command"),
    path("admin/curation/<str:target_type>/<uuid:target_id>/field-decisions/", CurationDecisionView.as_view(), name="curation-field-decision"),
    path("admin/curation/<str:target_type>/<uuid:target_id>/field-decisions/commands/<uuid:request_id>/", CurationDecisionReceiptView.as_view(), name="curation-field-decision-receipt"),
    path("admin/editions/<uuid:edition_id>/field-decisions/commands/<uuid:request_id>/", AssistantReceiptView.as_view(), name="field-assistant-command-receipt"),
    path("admin/visual-review/references/<int:page>/", VisualReviewReferenceView.as_view(), name="admin-visual-review-reference"),
    path("admin/local-services/", LocalServicesView.as_view(), name="local-services"),
    path("admin/local-services/check/", LocalServiceCheckView.as_view(), name="local-service-check"),
    path("admin/local-services/history/", LocalServiceHistoryView.as_view(), name="local-service-history"),
    path("admin/local-services/receipts/<uuid:request_id>/", LocalServiceReceiptView.as_view(), name="local-service-receipt"),
    path("theory-system/directory/", TheoryDirectoryView.as_view(), name="theory-system-directory"),
    path("admin/discovery-index/", DiscoveryIndexView.as_view(), name="admin-discovery-index"),
    path("admin/curation-projects/", CurationProjectView.as_view(), name="curation-projects"),
    path("admin/curation-projects/people/", CurationProjectPeopleView.as_view(), name="curation-project-people"),
    path("admin/curation-projects/commands/<uuid:request_id>/", CurationProjectReceiptView.as_view(), name="curation-project-receipt"),
    path("admin/curation-projects/<uuid:project_id>/", CurationProjectDetailView.as_view(), name="curation-project-detail"),
    path("admin/curation-projects/<uuid:project_id>/materials/", CurationProjectMaterialsView.as_view(), name="curation-project-materials"),
    path("admin/curation-projects/<uuid:project_id>/sources/", CurationProjectSourcesView.as_view(), name="curation-project-sources"),
    path("admin/curation-projects/<uuid:project_id>/preview/", CurationProjectPreviewView.as_view(), name="curation-project-preview"),
    path("admin/index-maintenance/", IndexMaintenanceView.as_view(), name="index-maintenance"),
    path("admin/index-maintenance/commands/<uuid:request_id>/", IndexMaintenanceReceiptView.as_view(), name="index-maintenance-receipt"),
    path("admin/index-maintenance/terms/", IndexTermsView.as_view(), name="index-maintenance-terms"),
    path("admin/index-maintenance/query/", IndexQueryView.as_view(), name="index-maintenance-query"),
    path("admin/index-maintenance/query/commands/<uuid:request_id>/", IndexQueryReceiptView.as_view(), name="index-maintenance-query-receipt"),
    path("admin/index-maintenance/knowledge-terms/", KnowledgeTermsCommandView.as_view(), name="index-knowledge-terms-command"),
    path("admin/index-maintenance/knowledge-terms/commands/<uuid:request_id>/", KnowledgeTermsReceiptView.as_view(), name="index-knowledge-terms-receipt"),
    path("admin/index-maintenance/knowledge-terms/<uuid:node_id>/", KnowledgeTermsSourceView.as_view(), name="index-knowledge-terms-source"),
    path("admin/evidence-curation/sources/", CurationSourcesView.as_view(), name="admin-curation-sources"),
    path("admin/evidence-curation/<str:object_type>/<uuid:object_id>/", AdminEvidenceCurationView.as_view(), name="admin-evidence-curation"),
    path("admin/evidence-curation/<str:object_type>/<uuid:object_id>/published/",
         PublishedEvidencePreviewView.as_view(), name="admin-evidence-curation-published"),
    path("admin/evidence-curation/<str:object_type>/<uuid:object_id>/publish/", PublishEvidenceCurationView.as_view(), name="admin-evidence-curation-publish"),
    path("evidence-curation/<str:object_type>/<uuid:object_id>/", PublicEvidenceCurationView.as_view(), name="public-evidence-curation"),
    path("admin/scholar-relations/", AdminScholarRelationListView.as_view(), name="admin-scholar-relation-list"),
    path("admin/theory-system/nodes/<uuid:pk>/merges/", NodeMergeHistoryView.as_view(), name="node-merge-history"),
    path("admin/theory-system/merges/commands/<uuid:request_id>/", NodeMergeReceiptView.as_view(), name="node-merge-receipt"),
    path("admin/theory-system/nodes/commands/<uuid:request_id>/", NodeSaveReceiptView.as_view(), name="node-save-receipt"),
    path("admin/theory-system/relations/commands/<uuid:request_id>/", KnowledgeRelationReceiptView.as_view(), name="knowledge-relation-receipt"),
    path("admin/scholars/<uuid:scholar_id>/links/<str:kind>/", ScholarLinkView.as_view(), name="scholar-link-list"),
    path("admin/theory-system/nodes/<uuid:node_id>/relations/", NodeRelationDirectoryView.as_view(), name="node-relation-directory"),
    path("admin/scholars/<uuid:scholar_id>/knowledge-relations/", ScholarKnowledgeRelationDirectoryView.as_view(), name="scholar-knowledge-relation-directory"),
    path("admin/scholars/<uuid:scholar_id>/concept-usages/", ScholarConceptUsagesView.as_view(), name="scholar-concept-usages"),
    path("admin/scholar-links/<str:kind>/commands/<uuid:request_id>/", ScholarLinkReceiptView.as_view(), name="scholar-link-receipt"),
    path("admin/scholar-relations/commands/<uuid:request_id>/", ScholarRelationReceiptView.as_view(), name="scholar-relation-receipt"),
    path("admin/scholar-relations/<uuid:pk>/", AdminScholarRelationDetailView.as_view(), name="admin-scholar-relation-detail"),
    path("admin/scholar-relations/<uuid:pk>/publish/", PublishScholarRelationView.as_view(), name="admin-scholar-relation-publish"),
    path("admin/scholar-relations/<uuid:pk>/archive/", ArchiveScholarRelationView.as_view(), name="admin-scholar-relation-archive"),
    path("scholar-relations/", PublicScholarRelationListView.as_view(), name="public-scholar-relation-list"),
    path("admin/today-work/", TodayWorkView.as_view(), name="admin-today-work"),
    path("admin/search/", AdminSearchView.as_view(), name="admin-global-search"),
    path("admin/work-notices/", WorkNoticesView.as_view(), name="admin-work-notices"),
    path("admin/curation-drafts/", CurationDraftQueueView.as_view(), name="admin-curation-drafts"),
    path("admin/recommendation-issues/<uuid:issue_id>/assistant/", EditorialAssistanceListView.as_view(), name="editorial-assistance-list"),
    path("admin/recommendation-issues/<uuid:issue_id>/assistant/commands/<uuid:request_id>/", EditorialAssistanceReceiptView.as_view(), name="editorial-assistance-receipt"),
    path("admin/recommendation-issues/<uuid:issue_id>/assistant/<uuid:job_id>/", EditorialAssistanceDetailView.as_view(), name="editorial-assistance-detail"),
    path("admin/curation/web-search/", CurationWebSearchView.as_view(), name="admin-curation-web-search"),
    path("admin/bibliographic-candidates/", BibliographicCandidatesView.as_view(), name="admin-bibliographic-candidates"),
    path("recommendation-issues/", PublicIssueListView.as_view(), name="recommendation-issue-list"),
    path("recommendation-issues/<slug:slug>/", PublicIssueDetailView.as_view(), name="recommendation-issue-detail"),
    path("recommendation-issues/<slug:slug>/curator-avatar/", PublicCuratorAvatarView.as_view(), name="public-curator-avatar"),
    path("admin/recommendation-issues/<uuid:issue_id>/curator-avatar/", AdminCuratorAvatarView.as_view(), name="admin-curator-avatar"),
    path("recommendation-issues/<slug:slug>/save-list/", SaveIssueReadingListView.as_view(), name="recommendation-issue-save-list"),
    path("recommendation-issues/<slug:slug>/items/<uuid:item_id>/cover/", IssueItemCoverView.as_view(), name="recommendation-issue-item-cover"),
    path("admin/recommendation-issues/", AdminIssueListView.as_view(), name="admin-recommendation-issue-list"),
    path("admin/recommendation-issues/create/", IssueCreateView.as_view(), name="admin-issue-create"),
    path("admin/recommendation-issues/proposals/<uuid:proposal_id>/", IssueProposalPreviewView.as_view(), name="admin-issue-proposal-preview"),
    path("admin/recommendation-issues/create/commands/<uuid:request_id>/", IssueCreateReceiptView.as_view(), name="admin-issue-create-receipt"),
    path("admin/recommendation-issues/<uuid:issue_id>/", AdminIssueDetailView.as_view(), name="admin-recommendation-issue-detail"),
    path("admin/recommendation-issues/<uuid:issue_id>/preview/", AdminIssuePreviewView.as_view(), name="admin-recommendation-issue-preview"),
    path("admin/recommendation-issues/<uuid:issue_id>/history/", IssueHistoryView.as_view(), name="admin-issue-history"),
    path("admin/recommendation-issues/<uuid:issue_id>/sources/", IssueSourcesView.as_view(), name="admin-issue-sources"),
    path("admin/recommendation-issues/<uuid:issue_id>/suggestions/", IssueSuggestionsView.as_view(), name="admin-issue-suggestions"),
    path("admin/recommendation-issues/<uuid:issue_id>/presence/", IssuePresenceView.as_view(), name="admin-issue-presence"),
    path("admin/recommendation-issues/<uuid:issue_id>/publish/", AdminIssuePublishView.as_view(), name="admin-recommendation-issue-publish"),
    path("admin/recommendation-issues/<uuid:issue_id>/items/<uuid:item_id>/link/", AdminIssueLinkView.as_view(), name="admin-recommendation-issue-link"),
    path("admin/recommendation-issues/<uuid:issue_id>/items/<uuid:item_id>/cover/", AdminIssueItemCoverView.as_view(), name="admin-recommendation-issue-item-cover"),
    path("admin/site-content/", AdminSiteContentView.as_view(), name="admin-site-content"),
    path("admin/site-content/review/", SiteReviewView.as_view(), name="admin-site-review"),
    path("admin/site-content/history/", SiteHistoryView.as_view(), name="admin-site-history"),
    path("admin/site-content/restore/", SiteRestoreView.as_view(), name="admin-site-restore"),
    path("admin/site-content/sources/", SiteSourcesView.as_view(), name="admin-site-sources"),
    path("admin/site-content/commands/<uuid:request_id>/", SiteReceiptView.as_view(), name="admin-site-receipt"),
    path("admin/site-content/preview/", AdminSitePreviewView.as_view(), name="admin-site-content-preview"),
    path("admin/site-content/publish/", AdminSitePublishView.as_view(), name="admin-site-content-publish"),
    path("editorial-media/<uuid:rendition_id>/", PublicEditorialMediaView.as_view(), name="editorial-media-file"),
    path("admin/editions/<uuid:edition_id>/cover/", EditionCoverView.as_view(), name="admin-edition-cover"),
    path("admin/editions/<uuid:edition_id>/media-workspace/", MediaWorkspaceView.as_view(), name="media-workspace"),
    path("admin/media-legacy/<str:object_type>/<uuid:object_id>/", LegacyImageHistoryView.as_view(), name="media-legacy-history"),
    path("admin/media-legacy/<str:object_type>/<uuid:object_id>/file/", LegacyImageFileView.as_view(), name="media-legacy-file"),
    path("admin/media-objects/<str:object_type>/<uuid:object_id>/", ObjectMediaWorkspaceView.as_view(), name="object-media-workspace"),
    path("admin/media-objects/<str:object_type>/<uuid:object_id>/commands/<uuid:request_id>/", ObjectMediaReceiptView.as_view(), name="object-media-workspace-receipt"),
    path("admin/media-objects/<str:object_type>/<uuid:object_id>/legacy/", ObjectMediaLegacyFileView.as_view(), name="object-media-legacy-file"),
    path("admin/editions/<uuid:edition_id>/media-workspace/commands/<uuid:request_id>/", MediaWorkspaceReceiptView.as_view(), name="media-workspace-receipt"),
    path("admin/media/<uuid:media_id>/source/", MediaSourceFileView.as_view(), name="media-source-file"),
    path("admin/editions/<uuid:edition_id>/files/", EditionFileView.as_view(), name="edition-file-submit"),
    path("admin/works/<uuid:work_id>/files/", WorkFilesView.as_view(), name="work-files"),
    path("admin/works/<uuid:work_id>/editions/", NewWorkEditionView.as_view(), name="work-edition-create"),
    path("admin/editions/<uuid:edition_id>/files/impact.csv", EditionFileImpactCSVView.as_view(), name="edition-file-impact-csv"),
    path("admin/editions/<uuid:edition_id>/files/requests/<uuid:request_key>/", EditionFileRequestView.as_view(), name="edition-file-request"),
    path("admin/editions/<uuid:edition_id>/files/<uuid:asset_id>/generate-reader/", EditionGenerateReaderView.as_view(), name="edition-generate-reader"),
    path("admin/editions/<uuid:edition_id>/files/<uuid:asset_id>/rights/", EditionFileRightsView.as_view(), name="edition-file-rights"),
    path("admin/editions/<uuid:edition_id>/files/<uuid:asset_id>/prepare-public/", EditionPreparePublicFileView.as_view(), name="edition-file-prepare-public"),
    path("admin/editions/<uuid:edition_id>/files/<uuid:asset_id>/adopt/", EditionFileAdoptionView.as_view(), name="edition-file-adopt"),
    path("admin/editions/<uuid:edition_id>/files/<uuid:asset_id>/content/", EditionFileContentView.as_view(), name="edition-file-content"),
    path("admin/knowledge-media/<str:object_type>/<uuid:object_id>/", KnowledgeImageSelectionView.as_view(), name="knowledge-image-selection"),
    path("knowledge-media/<str:object_type>/<uuid:object_id>/file/", PublicKnowledgeImageView.as_view(), name="public-knowledge-image"),
    path("admin/people/", AdminPersonSearchView.as_view(), name="person-search"),
    path("admin/people/workspace/", AuthorityDirectoryView.as_view(), name="person-authority-directory"),
    path("admin/people/workspace/preview/", AuthorityPreviewView.as_view(), name="person-authority-preview"),
    path("admin/people/workspace/command/", AuthorityCommandView.as_view(), name="person-authority-command"),
    path("admin/people/workspace/receipts/<uuid:request_id>/", AuthorityReceiptView.as_view(), name="person-authority-receipt"),
    path("admin/people/<uuid:person_id>/workspace/", AuthorityDetailView.as_view(), name="person-authority-detail"),
    path("admin/scholars/<uuid:scholar_id>/portrait/", ScholarPortraitSelectionView.as_view(), name="scholar-portrait-selection"),
    path("people/<uuid:person_id>/portrait/", PublicPersonPortraitView.as_view(), name="public-person-portrait"),
    path("admin/people/merge-records/", AdminPersonMergeHistoryView.as_view(), name="person-merge-history"),
    path("admin/people/<uuid:person_id>/duplicates/", AdminPersonDuplicateView.as_view(), name="person-duplicates"),
    path("admin/people/<uuid:person_id>/merge-preview/", AdminPersonMergePreviewView.as_view(), name="person-merge-preview"),
    path("admin/people/<uuid:person_id>/merge/", AdminPersonMergeView.as_view(), name="person-merge"),
    path("admin/people/merge-records/<uuid:record_id>/", AdminPersonMergeRecordView.as_view(), name="person-merge-record"),
    path("admin/people/merge-records/<uuid:record_id>/rollback/", AdminPersonMergeRollbackView.as_view(), name="person-merge-rollback"),
    path("works/<uuid:work_id>/cover-metadata/", PublicCoverMetadataView.as_view(), name="public-cover-metadata"),
    path("admin/editions/<uuid:edition_id>/media/cover/", WorkCoverMediaSelectionView.as_view(), name="work-cover-media-selection"),
    path("admin/editions/<uuid:edition_id>/media/recommendation/", WorkRecommendationMediaSelectionView.as_view(), name="work-recommendation-media-selection"),
    path("works/<uuid:work_id>/recommendation-image-metadata/", PublicRecommendationMetadataView.as_view(), name="public-recommendation-metadata"),
    path("admin/works/<uuid:work_id>/recommendation-image/metadata/", RecommendationImageMetadataView.as_view(), name="recommendation-image-metadata"),
    path("admin/media/", MediaListView.as_view(), name="media-list"),
    path("admin/media/collection/", MediaCollectionView.as_view(), name="media-collection"),
    path("admin/media/<uuid:media_id>/workspace/", MediaLibraryWorkspaceView.as_view(), name="media-library-workspace"),
    path("admin/media/<uuid:media_id>/workspace/commands/<uuid:request_id>/", MediaLibraryReceiptView.as_view(), name="media-library-receipt"),
    path("admin/media/<uuid:media_id>/", MediaDetailView.as_view(), name="media-detail"),
    path("admin/media/<uuid:media_id>/renditions/", MediaRenditionView.as_view(), name="media-rendition"),
    path("admin/media/renditions/<uuid:rendition_id>/file/", MediaRenditionFileView.as_view(), name="media-rendition-file"),
    path("admin/editions/<uuid:edition_id>/publication/history/", PublicationHistoryView.as_view(), name="publication-history"),
    path("admin/editions/<uuid:edition_id>/publication/prepare/", PublicationPrepareView.as_view(), name="publication-prepare"),
    path("admin/editions/<uuid:edition_id>/primary/", PrimaryEditionView.as_view(), name="edition-primary"),
    path("admin/editions/<uuid:edition_id>/publication/rollback/", PublicationRollbackView.as_view(), name="publication-rollback"),
    path("admin/catalog-field-contracts/", CatalogFieldContractView.as_view(), name="catalog-field-contracts"),
    path("admin/cataloging-sessions/<uuid:session_id>/metadata/import/", CatalogingMetadataImportView.as_view(), name="cataloging-metadata-import"),
    path("admin/cataloging-sessions/<uuid:session_id>/metadata/<uuid:candidate_id>/decision/", CatalogingMetadataDecisionView.as_view(), name="cataloging-metadata-decision"),
    path("admin/cataloging-sessions/", CatalogingSessionListView.as_view(), name="cataloging-session-list"),
    path("admin/manual-catalog/", ManualCatalogView.as_view(), name="manual-catalog"),
    path("admin/library/works/<uuid:work_id>/edits/commands/<uuid:request_id>/", WorkWorkspaceReceiptView.as_view(), name="workspace-save-receipt"),
    path("admin/manual-catalog/commands/<uuid:request_id>/", ManualCatalogReceiptView.as_view(), name="manual-catalog-receipt"),
    path("admin/manual-catalog/candidates/", ManualCatalogCandidatesView.as_view(), name="manual-catalog-candidates"),
    path("admin/editions/<uuid:edition_id>/supporting-materials/", SupportingMaterialsView.as_view(), name="edition-supporting-materials"),
    path("admin/editions/<uuid:edition_id>/supporting-materials/commands/<uuid:request_id>/", SupportingReceiptView.as_view(), name="edition-supporting-material-receipt"),
    path("admin/cataloging-sessions/<uuid:session_id>/", CatalogingSessionDetailView.as_view(), name="cataloging-session-detail"),
    path("admin/cataloging-sessions/<uuid:session_id>/abandon/", CatalogingSessionAbandonView.as_view(), name="cataloging-session-abandon"),
    path("admin/cataloging-sessions/<uuid:session_id>/candidates/<uuid:candidate_id>/decision/", CatalogingCandidateDecisionView.as_view(), name="cataloging-candidate-decision"),
    path("admin/editions/<uuid:edition_id>/knowledge-status/", AdminKnowledgePublicationStatusView.as_view(), name="admin-edition-knowledge-status"),
    path("admin/knowledge-publications/status/", AdminKnowledgePublicationStatusView.as_view(), name="admin-knowledge-publication-status"),
    path("admin/knowledge-publications/<str:object_type>/<uuid:object_id>/history/", KnowledgeHistoryView.as_view(), name="admin-knowledge-publication-history"),
    path("admin/knowledge-publications/<uuid:event_id>/retry/", AdminKnowledgePublicationRetryView.as_view(), name="admin-knowledge-publication-retry"),
    path(
        "admin/field-assistant/lookup/",
        AdminFieldAssistantLookupView.as_view(),
        name="admin-field-assistant-lookup",
    ),
    path(
        "admin/field-assistant/adopt/",
        AdminFieldAssistantAdoptView.as_view(),
        name="admin-field-assistant-adopt",
    ),
    path(
        "admin/field-assistant/reject/",
        AdminFieldAssistantRejectView.as_view(),
        name="admin-field-assistant-reject",
    ),
    path(
        "admin/field-assistant/create/",
        AdminFieldAssistantCreateView.as_view(),
        name="admin-field-assistant-create",
    ),
    path(
        "admin/field-assistant/duplicates/",
        AdminFieldAssistantDuplicateView.as_view(),
        name="admin-field-assistant-duplicates",
    ),
    path(
        "admin/editorial-revisions/",
        AdminEditorialRevisionListCreateView.as_view(),
        name="admin-editorial-revision-list",
    ),
    path(
        "admin/editorial-revisions/<uuid:pk>/",
        AdminEditorialRevisionDetailView.as_view(),
        name="admin-editorial-revision-detail",
    ),
    path(
        "admin/editorial-revisions/<uuid:pk>/publish/",
        AdminEditorialRevisionPublishView.as_view(),
        name="admin-editorial-revision-publish",
    ),
    path(
        "admin/workflows/queue/",
        WorkflowQueueView.as_view(),
        name="admin-workflow-queue",
    ),
    path(
        "admin/library/works/",
        WorkLibraryListView.as_view(),
        name="admin-work-library-list",
    ),
    path("admin/editions/<uuid:edition_id>/journal-contents-candidates/", JournalContentsCandidatesView.as_view(), name="journal-contents-candidates"),
    path(
        "admin/library/works/<uuid:work_id>/",
        WorkMaintenanceWorkspaceView.as_view(),
        name="admin-work-maintenance-workspace",
    ),
    path(
        "admin/library/works/<uuid:work_id>/edits/",
        WorkWorkspaceEditsView.as_view(),
        name="admin-work-workspace-edits",
    ),
    path(
        "admin/library/works/<uuid:work_id>/sections/<str:step_key>/",
        WorkMaintenanceSectionView.as_view(),
        name="admin-work-maintenance-section",
    ),
    path(
        "admin/library/works/<uuid:work_id>/publication/",
        WorkMaintenancePublicationView.as_view(),
        name="admin-work-maintenance-publication",
    ),
    path(
        "admin/intake/<uuid:item_id>/sections/<str:step_key>/",
        IntakeWorkflowSectionView.as_view(),
        name="admin-intake-workflow-section",
    ),
    path(
        "admin/intake/<uuid:item_id>/suggestions/",
        IntakeWorkflowSuggestionView.as_view(),
        name="admin-intake-workflow-suggestions",
    ),
    path(
        "admin/library/works/<uuid:work_id>/suggestions/",
        MaintenanceWorkflowSuggestionView.as_view(),
        name="admin-work-maintenance-suggestions",
    ),
    path(
        "admin/workflow-suggestion-policies/",
        WorkflowSuggestionPolicyView.as_view(),
        name="admin-workflow-suggestion-policies",
    ),
    path(
        "admin/research/candidates/<uuid:candidate_id>/verify/",
        ResearchCandidateVerifyView.as_view(),
        name="admin-research-candidate-verify",
    ),
    path(
        "admin/research/leads/verify/",
        ResearchLeadVerifyView.as_view(),
        name="admin-research-lead-verify",
    ),
    path(
        "admin/intake/<uuid:item_id>/research/",
        IntakeResearchView.as_view(),
        name="admin-intake-research",
    ),
    path(
        "admin/library/works/<uuid:work_id>/research/",
        WorkResearchView.as_view(),
        name="admin-work-research",
    ),
    path(
        "admin/research/runs/<uuid:run_id>/",
        ResearchRunDetailView.as_view(),
        name="admin-research-run-detail",
    ),
    path(
        "admin/research/entity-discovery/",
        ResearchEntityDiscoveryView.as_view(),
        name="admin-research-entity-discovery",
    ),
    path(
        "admin/research/entity-decisions/",
        ResearchEntityDecisionView.as_view(),
        name="admin-research-entity-decisions",
    ),
    path(
        "admin/research/contracts/",
        ResearchContractView.as_view(),
        name="admin-research-contracts",
    ),
    path(
        "admin/research/generated-candidates/<str:candidate_kind>/<uuid:candidate_id>/decision/",
        ResearchGeneratedCandidateDecisionView.as_view(),
        name="admin-research-generated-candidate-decision",
    ),
    path(
        "admin/works/<uuid:work_id>/curation/",
        WorkCurationSummaryView.as_view(),
        name="admin-work-curation-summary",
    ),
    path(
        "admin/works/<uuid:work_id>/claim-candidates/<uuid:claim_id>/decision/",
        WorkClaimCandidateDecisionView.as_view(),
        name="admin-work-claim-candidate-decision",
    ),
    path(
        "admin/works/<uuid:work_id>/reading-path-placements/",
        WorkReadingPathPlacementListView.as_view(),
        name="admin-work-reading-path-placement-list",
    ),
    path(
        "admin/works/<uuid:work_id>/reading-path-placements/<uuid:item_id>/",
        WorkReadingPathPlacementDetailView.as_view(),
        name="admin-work-reading-path-placement-detail",
    ),
    path(
        "admin/works/<uuid:work_id>/recommendation-overrides/<str:placement>/",
        WorkRecommendationOverrideView.as_view(),
        name="admin-work-recommendation-override",
    ),
    path(
        "admin/query-lexicon/",
        AdminQueryLexiconWorkspaceView.as_view(),
        name="admin-query-lexicon-workspace",
    ),
    path(
        "admin/query-lexicon/terms/",
        AdminQueryLexiconTermInspectorView.as_view(),
        name="admin-query-lexicon-term-inspector",
    ),
    path(
        "admin/knowledge-workspace/",
        AdminKnowledgeWorkspaceView.as_view(),
        name="admin-knowledge-workspace",
    ),
    path(
        "admin/prompt-registry/",
        AdminPromptRegistryView.as_view(),
        name="admin-prompt-registry",
    ),
    path(
        "admin/system-status/",
        AdminSystemStatusView.as_view(),
        name="admin-system-status",
    ),
    path(
        "admin/functional-health/",
        AdminFunctionalHealthView.as_view(),
        name="admin-functional-health",
    ),
    path(
        "admin/research-sources/",
        AdminResearchSourceRegistryView.as_view(),
        name="admin-research-source-registry",
    ),
    path(
        "admin/provider-secrets/",
        AdminProviderSecretView.as_view(),
        name="admin-provider-secrets",
    ),
    path(
        "admin/page-preview/editions/<uuid:edition_id>/",
        AdminWorkPagePreviewView.as_view(),
        name="admin-work-page-preview",
    ),
    path(
        "admin/knowledge-preview/<str:object_type>/<uuid:object_id>/",
        AdminKnowledgeObjectPreviewView.as_view(),
        name="admin-knowledge-object-preview",
    ),
    path(
        "admin/projection-status/<str:target_type>/<uuid:target_id>/",
        AdminProjectionStatusView.as_view(),
        name="admin-projection-status",
    ),
    path(
        "admin/projection-status/<str:target_type>/<uuid:target_id>/refresh/",
        AdminProjectionRefreshView.as_view(),
        name="admin-projection-refresh",
    ),
    path(
        "admin/intake/<uuid:item_id>/",
        AdminIntakeWorkspaceView.as_view(),
        name="admin-intake-workspace",
    ),
    path(
        "admin/candidate-review/",
        AdminCandidateReviewView.as_view(),
        name="admin-candidate-review",
    ),
    path(
        "admin/candidate-review/<str:candidate_kind>/<uuid:candidate_id>/decision/",
        AdminCandidateReviewDecisionView.as_view(),
        name="admin-candidate-review-decision",
    ),
    path(
        "admin/field-enrichment/",
        AdminFieldEnrichmentView.as_view(),
        name="admin-field-enrichment",
    ),
    path(
        "admin/field-enrichment/policies/",
        AdminFieldEnrichmentPolicyView.as_view(),
        name="admin-field-enrichment-policies",
    ),
    path(
        "admin/field-enrichment/candidates/<uuid:candidate_id>/",
        AdminFieldEnrichmentCandidateDetailView.as_view(),
        name="admin-field-enrichment-candidate-detail",
    ),
    path(
        "admin/field-enrichment/candidates/<uuid:candidate_id>/decision/",
        AdminFieldEnrichmentDecisionView.as_view(),
        name="admin-field-enrichment-candidate-decision",
    ),
    path(
        "admin/new-authority-candidates/",
        AdminNewAuthorityCandidateView.as_view(),
        name="admin-new-authority-candidates",
    ),
    path(
        "admin/authority-suggestions/",
        AdminAuthoritySuggestionView.as_view(),
        name="admin-authority-suggestions",
    ),
    path("site-config/", SiteConfigView.as_view(), name="site-config"),
    path("site-stats/", SiteStatsView.as_view(), name="site-stats"),
    path("about-blocks/", AboutPageBlockListView.as_view(), name="about-page-block-list"),
    path("knowledge-matrix/", KnowledgeMatrixView.as_view(), name="knowledge-matrix"),
    path("theory-system/overview/", TheorySystemOverviewView.as_view(), name="theory-system-overview"),
    path("theory-system/nodes/<slug:slug>/citation/", KnowledgeEntryCitationView.as_view(), name="knowledge-entry-citation"),
    path("theory-system/nodes/", KnowledgeNodeListView.as_view(), name="knowledge-node-list"),
    path("theory-system/nodes/<slug:slug>/", KnowledgeNodeDetailView.as_view(), name="knowledge-node-detail"),
    path(
        "theory-system/disciplines/<slug:slug>/",
        TheoryDisciplineDetailView.as_view(),
        name="theory-system-discipline-detail",
    ),
    path("theory-system/timeline/", NormalizedTimelineListView.as_view(), name="normalized-theory-timeline"),
    path("theory-system/timeline/<uuid:pk>/", NormalizedTimelineDetailView.as_view(), name="normalized-theory-timeline-detail"),
    path("theory-system/timeline/<uuid:pk>/image/", PublicTimelineImageView.as_view(), name="timeline-public-image"),
    path("theory-system/graph/", LocalTheoryGraphView.as_view(), name="local-theory-graph"),
    path(
        "theory-system/evidence/<uuid:pk>/focus/",
        PublicEvidenceFocusView.as_view(),
        name="theory-evidence-focus",
    ),
    path("theory-system/reading-paths/", ReadingPathListView.as_view(), name="reading-path-list"),
    path(
        "theory-system/reading-paths/<slug:slug>/",
        ReadingPathDetailView.as_view(),
        name="reading-path-detail",
    ),
    path("disciplines/", DisciplineListView.as_view(), name="discipline-list"),
    path("disciplines/<slug:slug>/", DisciplineDetailView.as_view(), name="discipline-detail"),
    path("subdisciplines/", SubdisciplineListView.as_view(), name="subdiscipline-list"),
    path("subdisciplines/<slug:slug>/", SubdisciplineDetailView.as_view(), name="subdiscipline-detail"),
    path("theory-timeline/", TheoryTimelineListView.as_view(), name="theory-timeline"),
    path("theory-graph/", TheoryGraphView.as_view(), name="theory-graph"),
    path("recommendations/", RecommendationListView.as_view(), name="recommendation-list"),
    path("admin/disciplines/", AdminDisciplineListView.as_view(), name="admin-discipline-list"),
    path("admin/recycle/", AdminRecycleView.as_view(), name="admin-recycle"),
    path("admin/recycle/receipts/<uuid:request_id>/", AdminRecoveryReceiptView.as_view(), name="admin-recovery-receipt"),
    path("admin/recycle/<str:kind>/<uuid:object_id>/", AdminRecycleDetailView.as_view(), name="admin-recycle-detail"),
    path("admin/recycle/<str:kind>/<uuid:object_id>/related/", AdminRecycleRelatedView.as_view(), name="admin-recycle-related"),
    path("admin/disciplines/<uuid:pk>/", AdminDisciplineDetailView.as_view(), name="admin-discipline-detail"),
    path("admin/subdisciplines/", AdminSubdisciplineListView.as_view(), name="admin-subdiscipline-list"),
    path("admin/subdisciplines/<uuid:pk>/", AdminSubdisciplineDetailView.as_view(), name="admin-subdiscipline-detail"),
    path(
        "admin/lifecycle/<slug:kind>/<uuid:pk>/",
        AdminEntityLifecycleView.as_view(),
        name="admin-entity-lifecycle",
    ),
    path("admin/theory-timeline/commands/<uuid:request_id>/", TimelineSaveReceiptView.as_view(), name="timeline-save-receipt"),
    path("admin/theory-timeline/similar/", TimelineSimilarView.as_view(), name="timeline-similar"),
    path("admin/theory-timeline/merge-preview/", TimelineMergePreviewView.as_view(), name="timeline-merge-preview"),
    path("admin/theory-timeline/merge/", TimelineMergeView.as_view(), name="timeline-merge"),
    path("admin/theory-timeline/merges/commands/<uuid:request_id>/", TimelineMergeReceiptView.as_view(), name="timeline-merge-receipt"),
    path("admin/theory-timeline/merges/<uuid:pk>/", TimelineMergeRecordView.as_view(), name="timeline-merge-record"),
    path("admin/theory-timeline/<uuid:pk>/merges/", TimelineMergeHistoryView.as_view(), name="timeline-merge-history"),
    path("admin/theory-timeline/editions/<uuid:edition_id>/participants/", TimelineEditionParticipantsView.as_view(), name="timeline-edition-participants"),
    path("admin/theory-timeline/", AdminTheoryTimelineListView.as_view(), name="admin-theory-timeline-list"),
    path("admin/theory-timeline/<uuid:pk>/", AdminTheoryTimelineDetailView.as_view(), name="admin-theory-timeline-detail"),
    path("admin/recommendations/", AdminRecommendationListView.as_view(), name="admin-recommendation-list"),
    path("admin/recommendations/<str:placement>/", AdminRecommendationPolicyView.as_view(), name="admin-recommendation-policy"),
    path("admin/recommendations/<str:placement>/refresh/commands/<uuid:request_id>/", RecommendationRefreshReceiptView.as_view(), name="admin-recommendation-refresh-receipt"),
    path("admin/recommendations/<str:placement>/refresh/", AdminRecommendationRefreshView.as_view(), name="admin-recommendation-refresh"),
    path("admin/recommendations/<str:placement>/preview/", AdminRecommendationPreviewView.as_view(), name="admin-recommendation-preview"),
    path("admin/recommendation-overrides/", AdminRecommendationOverrideListView.as_view(), name="admin-recommendation-override-list"),
    path("admin/recommendation-overrides/<uuid:pk>/", AdminRecommendationOverrideDetailView.as_view(), name="admin-recommendation-override-detail"),
    path("admin/about-blocks/", AdminAboutPageBlockListView.as_view(), name="admin-about-page-block-list"),
    path("admin/about-blocks/<uuid:pk>/", AdminAboutPageBlockDetailView.as_view(), name="admin-about-page-block-detail"),
    path("admin/knowledge-relations/<str:kind>/", AdminKnowledgeRelationListCreateView.as_view(), name="admin-knowledge-relation-list"),
    path("admin/knowledge-relations/<str:kind>/<uuid:pk>/", AdminKnowledgeRelationDetailView.as_view(), name="admin-knowledge-relation-detail"),
    path(
        "admin/theory-system/nodes/",
        AdminKnowledgeNodeListView.as_view(),
        name="admin-knowledge-node-list",
    ),
    path(
        "admin/theory-system/nodes/<uuid:pk>/",
        AdminKnowledgeNodeDetailView.as_view(),
        name="admin-knowledge-node-detail",
    ),
    path(
        "admin/theory-system/nodes/<uuid:pk>/versions/",
        AdminKnowledgeNodeVersionListView.as_view(),
        name="admin-knowledge-node-versions",
    ),
    path(
        "admin/theory-system/nodes/<uuid:pk>/merge-preview/",
        AdminKnowledgeNodeMergePreviewView.as_view(),
        name="admin-knowledge-node-merge-preview",
    ),
    path(
        "admin/theory-system/nodes/<uuid:pk>/merge/",
        AdminKnowledgeNodeMergeView.as_view(),
        name="admin-knowledge-node-merge",
    ),
    path(
        "admin/theory-system/merges/<uuid:record_id>/rollback/",
        AdminKnowledgeNodeMergeRollbackView.as_view(),
        name="admin-knowledge-node-merge-rollback",
    ),
    path(
        "admin/theory-system/relations/",
        AdminNormalizedRelationListView.as_view(),
        name="admin-normalized-relation-list",
    ),
    path(
        "admin/theory-system/relations/<uuid:pk>/",
        AdminNormalizedRelationDetailView.as_view(),
        name="admin-normalized-relation-detail",
    ),
    path(
        "admin/theory-system/relations/<uuid:pk>/versions/",
        AdminKnowledgeRelationVersionListView.as_view(),
        name="admin-normalized-relation-versions",
    ),
    path(
        "admin/theory-system/work-relations/",
        AdminWorkNodeRelationListView.as_view(),
        name="admin-work-node-relation-list",
    ),
    path(
        "admin/theory-system/work-relations/<uuid:pk>/",
        AdminWorkNodeRelationDetailView.as_view(),
        name="admin-work-node-relation-detail",
    ),
    path(
        "admin/theory-system/evidence/",
        AdminEvidenceListView.as_view(),
        name="admin-theory-evidence-list",
    ),
    path(
        "admin/theory-system/evidence/<uuid:pk>/",
        AdminEvidenceDetailView.as_view(),
        name="admin-theory-evidence-detail",
    ),
    path("admin/theory-system/review-tasks/commands/<uuid:request_id>/", TheoryReviewReceiptView.as_view(), name="theory-review-receipt"),
    path(
        "admin/theory-system/review-tasks/",
        AdminTheoryReviewTaskListView.as_view(),
        name="admin-theory-review-task-list",
    ),
    path(
        "admin/theory-system/review-tasks/<uuid:pk>/",
        AdminTheoryReviewTaskDetailView.as_view(),
        name="admin-theory-review-task-detail",
    ),
    path(
        "admin/theory-system/review-tasks/<uuid:pk>/action/",
        AdminTheoryReviewActionView.as_view(),
        name="admin-theory-review-task-action",
    ),
    path("admin/theory-system/reading-paths/commands/<uuid:request_id>/", PathSaveReceiptView.as_view(), name="path-save-receipt"),
    path("admin/theory-system/reading-paths/validate/", PathValidationView.as_view(), name="path-editor-validation"),
    path("admin/theory-system/reading-paths/preview/", PathPreviewView.as_view(), name="path-editor-preview"),
    path("admin/theory-system/reading-paths/routes/commands/<uuid:request_id>/", RouteReceiptView.as_view(), name="path-route-receipt"),
    path("admin/theory-system/reading-paths/<uuid:path_id>/routes/", RouteListView.as_view(), name="path-route-list"),
    path("admin/theory-system/reading-paths/<uuid:path_id>/routes/<uuid:candidate_id>/", RouteDetailView.as_view(), name="path-route-detail"),
    path(
        "admin/theory-system/reading-paths/",
        AdminReadingPathListView.as_view(),
        name="admin-reading-path-list",
    ),
    path(
        "admin/theory-system/reading-paths/<uuid:pk>/",
        AdminReadingPathDetailView.as_view(),
        name="admin-reading-path-detail",
    ),
    path("admin/reader-submission/", ReaderSubmissionSettingsView.as_view(), name="reader-submission-settings"),
    path("admin/ocr-runtime/", OcrRuntimeSettingsView.as_view(), name="ocr-runtime-settings"),
    path(
        "admin/semantic-runtime/",
        SemanticRuntimeSettingsView.as_view(),
        name="semantic-runtime-settings",
    ),
    path("admin/semantic-index/", SemanticIndexAdminView.as_view(), name="semantic-index-admin"),
    path(
        "admin/search-evaluations/sets/",
        SearchEvaluationSetListCreateView.as_view(),
        name="admin-search-evaluation-set-list",
    ),
    path(
        "admin/search-evaluations/sets/<uuid:pk>/",
        SearchEvaluationSetDetailView.as_view(),
        name="admin-search-evaluation-set-detail",
    ),
    path(
        "admin/search-evaluations/sets/<uuid:set_id>/queries/",
        SearchEvaluationQueryListCreateView.as_view(),
        name="admin-search-evaluation-query-list",
    ),
    path(
        "admin/search-evaluations/runs/",
        SearchEvaluationRunListCreateView.as_view(),
        name="admin-search-evaluation-run-list",
    ),
    path(
        "admin/search-evaluations/runs/<uuid:pk>/",
        SearchEvaluationRunDetailView.as_view(),
        name="admin-search-evaluation-run-detail",
    ),
    path(
        "admin/claim-benchmark/judgments/",
        ClaimBenchmarkJudgmentListCreateView.as_view(),
        name="admin-claim-benchmark-judgment-list",
    ),
    path(
        "admin/claim-benchmark/annotations/",
        ClaimBenchmarkAnnotationListCreateView.as_view(),
        name="admin-claim-benchmark-annotation-list",
    ),
    path(
        "admin/claim-benchmark/judgments/<uuid:pk>/",
        ClaimBenchmarkJudgmentDetailView.as_view(),
        name="admin-claim-benchmark-judgment-detail",
    ),
    path("admin/usage-analytics/", AdminUsageAnalyticsView.as_view(), name="admin-usage-analytics"),
    path(
        "admin/assets/<uuid:asset_id>/page-mapping/",
        AdminPageMappingWorkspaceView.as_view(),
        name="admin-page-mapping",
    ),
    path(
        "admin/editions/<uuid:edition_id>/reader-rendition/",
        AdminReaderRenditionPolicyView.as_view(),
        name="admin-reader-rendition-policy",
    ),
    path(
        "admin/semantic-index/test-query/",
        SemanticIndexTestQueryView.as_view(),
        name="semantic-index-test-query",
    ),
    path(
        "admin/works/<uuid:work_id>/cover-candidates/",
        AdminCoverCandidateListView.as_view(),
        name="admin-cover-candidate-list",
    ),
    path(
        "admin/works/<uuid:work_id>/recommendation-image/",
        AdminWorkRecommendationImageView.as_view(),
        name="admin-work-recommendation-image",
    ),
    path(
        "admin/works/<uuid:work_id>/cover-candidates/<uuid:candidate_id>/select/",
        AdminCoverCandidateSelectView.as_view(),
        name="admin-cover-candidate-select",
    ),
    path(
        "admin/works/<uuid:work_id>/cover-candidates/<uuid:candidate_id>/thumbnail/",
        AdminCoverCandidateThumbnailView.as_view(),
        name="admin-cover-candidate-thumbnail",
    ),
    path("admin/theory-schools/", AdminTheorySchoolListView.as_view(), name="admin-theory-school-list"),
    path("admin/theory-schools/<uuid:pk>/", AdminTheorySchoolDetailView.as_view(), name="admin-theory-school-detail"),
    path("admin/topics/organization/", TopicOrganizationView.as_view(), name="topic-organization"),
    path("admin/topics/association-choices/", TopicAssociationChoicesView.as_view(), name="topic-association-choices"),
    path("admin/topics/commands/<uuid:request_id>/", TopicReceiptView.as_view(), name="topic-save-receipt"),
    path("admin/topics/<uuid:pk>/organization-preview/", TopicOrganizationPreviewView.as_view(), name="topic-organization-preview"),
    path("admin/topics/", AdminTopicListView.as_view(), name="admin-topic-list"),
    path("admin/topics/<uuid:pk>/", AdminTopicDetailView.as_view(), name="admin-topic-detail"),
    path("admin/topics/<uuid:pk>/merge-preview/", AdminTopicMergePreviewView.as_view(), name="admin-topic-merge-preview"),
    path("admin/topics/<uuid:pk>/merge/", AdminTopicMergeView.as_view(), name="admin-topic-merge"),
    path("admin/scholars/", AdminScholarListView.as_view(), name="admin-scholar-list"),
    path("admin/scholars/<uuid:scholar_id>/work-selection/", ScholarWorkSelectionView.as_view(), name="scholar-work-selection"),
    path("admin/scholars/commands/<uuid:request_id>/", ScholarSaveReceiptView.as_view(), name="scholar-save-receipt"),
    path("admin/scholars/<uuid:pk>/", AdminScholarDetailView.as_view(), name="admin-scholar-detail"),
    path("works/", WorkListView.as_view(), name="work-list"),
    path("works/<uuid:work_id>/cover/", PublicWorkCoverView.as_view(), name="public-work-cover"),
    path(
        "works/<uuid:work_id>/recommendation-image/",
        PublicWorkRecommendationImageView.as_view(),
        name="public-work-recommendation-image",
    ),
    path("works/<slug:slug>/", WorkDetailView.as_view(), name="work-detail"),
    path("theory-schools/", TheorySchoolListView.as_view(), name="theory-school-list"),
    path("theory-schools/<slug:slug>/", TheorySchoolDetailView.as_view(), name="theory-school-detail"),
    path("topics/", TopicListView.as_view(), name="topic-list"),
    path("topics/<slug:slug>/", TopicDetailView.as_view(), name="topic-detail"),
    path("scholars/", ScholarListView.as_view(), name="scholar-list"),
    path("scholars/<str:slug>/", ScholarDetailView.as_view(), name="scholar-detail"),
    path("search/", GlobalSearchView.as_view(), name="global-search"),
    path("welcome/", WelcomeView.as_view(), name="catalog-welcome"),
    path("home/", HomeView.as_view(), name="catalog-home"),
    path("feedback/", PublicFeedbackView.as_view(), name="catalog-feedback"),
    path("admin/public-feedback/", AdminFeedbackListView.as_view(), name="catalog-admin-public-feedback"),
    path("admin/public-feedback/<uuid:feedback_id>/", AdminFeedbackDetailView.as_view(), name="catalog-admin-public-feedback-detail"),
    path("hot-searches/", HotSearchView.as_view(), name="hot-searches"),
    path("usage-events/", PublicUsageEventView.as_view(), name="usage-events"),
    path("semantic-search/", SemanticSearchView.as_view(), name="semantic-search"),
    path("viewpoint-search/", LegacyDiscoverySearchView.as_view(), name="viewpoint-search"),
    path("discovery-search/", DiscoverySearchView.as_view(), name="discovery-search"),
    path("discovery-search/first-page/", DiscoverySearchFirstPageView.as_view(),
         name="discovery-search-first-page"),
    path("discovery-search/<uuid:session_id>/", DiscoverySearchDetailView.as_view(), name="discovery-search-detail"),
    path("discovery-search/<uuid:session_id>/expand/", DiscoverySearchExpandView.as_view(), name="discovery-search-expand"),
    path("discovery-search/<uuid:session_id>/cancel/", DiscoverySearchCancelView.as_view(), name="discovery-search-cancel"),
    path("discovery-search/<uuid:session_id>/retry/", DiscoverySearchRetryView.as_view(), name="discovery-search-retry"),
    path("discovery-search/<uuid:session_id>/remove-document/", DiscoverySearchRemoveDocumentView.as_view(), name="discovery-search-remove-document"),
    path("discovery-search/<uuid:session_id>/context/", DiscoverySearchContextView.as_view(), name="discovery-search-context"),
    path("semantic-search/feedback/", SemanticSearchFeedbackView.as_view(), name="semantic-search-feedback"),
    path("passages/<uuid:pk>/focus/", PassageFocusView.as_view(), name="passage-focus"),
    path("parallel/versions/", ParallelVersionsView.as_view(), name="parallel-versions"),
    path("parallel/segments/", ParallelSegmentsView.as_view(), name="parallel-segments"),
    path("parallel/candidates/", ParallelCandidatesView.as_view(), name="parallel-candidates"),
    path("assets/<uuid:asset_id>/manifest/", PublicAssetManifestView.as_view(), name="asset-manifest"),
    path("assets/<uuid:asset_id>/outline/", PublicDocumentOutlineView.as_view(), name="asset-outline"),
    path("admin/assets/<uuid:asset_id>/outline/", AdminDocumentOutlineView.as_view(), name="admin-asset-outline"),
    path("admin/outline-rebuilds/", AdminOutlineRebuildBatchView.as_view(), name="admin-outline-rebuilds"),
    path("admin/outline-jobs/<uuid:job_id>/", AdminOutlineJobView.as_view(), name="admin-outline-job"),
    path(
        "assets/<uuid:asset_id>/pages/<int:page_index>/",
        PublicPageContentView.as_view(),
        name="asset-page-content",
    ),
    path("assets/<uuid:asset_id>/search/", DocumentSearchView.as_view(), name="document-search"),
    path("editions/<uuid:edition_id>/citations/", CitationView.as_view(), name="citation"),
    path("clean-copy/", CleanCopyView.as_view(), name="clean-copy"),
] + content_placement_urlpatterns
