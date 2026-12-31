"""Read-only directory of book curation surfaces. No ORM or live catalog access.

Fields are top-level draft keys for an operation, otherwise observed attributes or
admin references. Nested shape hints are not patches. The live target, permissions,
revision, locks and original validators remain authoritative.
"""

_WORK = "/works/{slug}"
_EDIT = "/admin/library/works/{work_id}?edition={edition_id}"
_FILE = "/admin/library/assets/{asset_id}"
_SCHOLAR = "/scholars/{slug}"
_PERSON = "/admin/scholars/{scholar_id}"
_NODE = "/theories/nodes/{slug}"
_NODE_EDIT = "/admin/theories/{node_id}"
_TOPIC = "/topics/{slug}"
_TOPIC_EDIT = "/admin/topics/{entity_id}"
_PATH = "/theories/reading-paths/{slug}"


def _page(label, section, target, fields, note, *, mode="draft", operation=None,
          route=None, admin_route=None, **details):
    """Use CurationTarget types for lookups, not entity-search kinds."""
    page = dict(label=label, section=section, target_types=target.split(), fields=fields.split(),
                mode=mode, note=note, **details)
    if operation or mode == "draft":
        page["operation"] = operation or "editorial"
    if route:
        page["route"] = route
    if admin_route:
        page["admin_route"] = admin_route
    return page


def _book(label, section, fields, note, **details):
    return _page(label, section, "work", fields, note, route=_WORK, admin_route=_EDIT, **details)


def _sections(base, *rows):
    """Public tabs point back to the responsible catalog entry, not a new write API."""
    return [dict(key=key, label=label, page=page,
                 route=base if key == "overview" else f"{base}/{key}")
            for key, label, page in rows]


_BOOK_FIELDS = (
    "version_label publication_year publication_date publisher publication_place "
    "journal_title volume issue page_range degree_institution degree_type report_institution "
    "isbn isbn10 isbn13 doi series series_number container_title extent responsibility_statement"
)
_NODE_FIELDS = (
    "canonical_name_zh canonical_name_en node_type slug summary definition core_questions "
    "basic_propositions theoretical_boundary editorial_details start_year end_year period_label "
    "parent primary_discipline sort_order aliases discipline_links image_selection "
    "subdiscipline_links topic_links"
)
_NODE_SECTIONS = _sections(
    _NODE, ("overview", "概览", "knowledge_node"), ("propositions", "命题与导读", "knowledge_node"),
    ("scholars", "学者", "scholars"), ("works", "馆藏作品", "work_knowledge"),
    ("concepts", "概念", "concept"), ("usages", "不同作者的用法", "concept_usage"),
    ("debates", "争论", "claims"), ("relations", "关系与图谱", "knowledge_relation"),
    ("timeline", "形成与变化", "timeline_event"), ("paths", "阅读路径", "reading_path"),
    ("contexts", "语境探索", "topic"), ("evidence", "原文依据", "evidence"),
    ("research", "继续研究", "research"),
)


def _node(label, note):
    return _page(label, "knowledge", "knowledge_node", _NODE_FIELDS, note,
                 route=_NODE, admin_route=_NODE_EDIT, create_operation="node_create",
                 sections=[dict(row) for row in _NODE_SECTIONS])


# Corresponds to admin_workflow.WORKFLOW_STEPS, the MCP requirements list and
# services.editorial_revision.TARGET_POLICIES. Do not advertise status changes.
PAGE_CATALOG = {
    "cataloging": _page("新建纯书目与查重", "bibliography", "work", "title editions",
        "按题名、责任者和书号查重。无作品 ID 的纯书目在网站新编目页建立，不能用编辑操作新建。",
        mode="admin_only", admin_route="/admin/cataloging/new", route="/library"),
    "work": _book("作品与原作信息", "bibliography",
        "title subtitle original_title uniform_title document_type language original_language "
        "first_publication_date translation_of search_aliases",
        "作品字段跨版本共享。区分原作首版年与本版出版年，检索异名不代替正式题名。", workflow_step="work"),
    "summary": _book("内容简介", "summary", "abstract",
        "核对本版出版社、作者机构或豆瓣内容简介，保留来源与版本。说明研究问题、材料和论证。编者提要不得标为官方原文或馆藏引文，资料不足标待核。", workflow_step="work"),
    "versions": _book("版本信息与获取状态", "bibliography", "edition_id assets",
        "先用馆藏查重结果选择版本，再按作品和版本读取。新增、替换和切换主版本需走原工作区。",
        mode="read_only", workflow_step="bibliography"),
    "bibliography": _book("选定版本书目", "bibliography", "bibliography",
        "按当前版本提交 bibliography.edition_id 和 bibliography.values。期刊目录仅用于相应文献类型。",
        workflow_step="bibliography", value_fields=(_BOOK_FIELDS + " publication_mode publisher_authority_id journal_contents").split()),
    "edition": _page("独立版本修订", "bibliography", "edition",
        _BOOK_FIELDS + " publisher_authority distribution_place distributor manufacture_place manufacturer citation_data",
        "按版本 ID 读取其独立修订号。此处为版本字段，不套用作品的 bibliography 包装。",
        route=_WORK, admin_route=_EDIT, workflow_step="bibliography"),
    "publisher": _page("出版机构规范档案", "bibliography", "publisher",
        "canonical_name aliases possible_places country valid_from valid_to notes",
        "按规范机构 ID 核对名称、别名、地点和沿革。须与本书版本相关。", admin_route=_EDIT),
    "contributors": _book("作者、编者与译者", "contributors", "contributors",
        "读取 data.contributors.items。提交 contributors.edition_id 与 values.contributors 整组，保留已有顺序、角色及章节范围。",
        workflow_step="contributors", value_fields=["contributors"],
        item_fields=["person_id", "role", "order", "scope"]),
    "authority": _page("新建规范对象候选", "contributors", "work", "edition_id field_name label details",
        "先查重。仅限字段助手开放的规范对象，建草稿后另行关联。不可凭同名合并人物。",
        operation="authority_create", field_names=["author", "translator", "publisher", "topic", "theory"],
        admin_route=_EDIT),
    "classification": _book("主学科、关联学科与分支", "classification", "classification",
        "读回的主学科与关联学科须整理为 disciplines，按 is_primary 标明主次。保留既有成员。",
        workflow_step="classification", value_fields=["disciplines", "subdisciplines"]),
    "discipline": _page("学科详情", "classification", "discipline",
        "code name foreign_name slug search_aliases description introduction image_selection sort_order curation_level",
        "修改共享学科档案会影响其他作品。单书归类使用作品的 classification。",
        route="/theories/disciplines/{slug}", admin_route="/admin/theories/disciplines",
        sections=[{"key": k, "label": title, "page": page, "route": route} for k, title, page, route in (
            ("theory_tradition", "理论传统", "theory", "/theories/disciplines/{slug}?type=theory_tradition"),
            ("subdiscipline", "子学科", "subdiscipline", "/subdisciplines?discipline={slug}"),
            ("debate", "关键争论", "knowledge_node", "/theories/disciplines/{slug}?type=debate"),
            ("works", "全部馆藏", "classification", "/explore?discipline={slug}"),
            ("timeline", "历史时间线", "timeline_event", "/theories/timeline?discipline={slug}"),
            ("graph", "局部理论图谱", "graph", "/theories/graph?discipline={slug}"))]),
    "subdiscipline": _page("分支学科详情", "classification", "subdiscipline",
        "name foreign_name slug search_aliases description discipline parent research_object core_questions "
        "formation_period research_directions methods representative_issues image_selection curation_level",
        "复核所属学科、父分支与方法。不可形成层级循环。",
        route="/subdisciplines/{slug}", admin_route="/admin/theories/subdisciplines",
        sections=[{"key": k, "label": title, "page": page, "route": "/subdisciplines/{slug}#" + k}
                  for k, title, page in (
            ("overview", "概览", "subdiscipline"), ("questions", "关键问题", "subdiscipline"),
            ("theories", "相关理论", "theory"), ("scholars", "代表性学者", "scholars"),
            ("works", "核心文献", "classification"), ("topics", "相关主题", "topic"),
            ("paths", "延伸阅读", "reading_path"), ("sources", "本页原文依据", "research"))]),
    "work_knowledge": _book("作品的理论、概念与主题", "knowledge", "knowledge",
        "按整组保留已有关系。理论传统用规范节点与角色区分，theories 仅作旧数据适配。原文定位须先核验。",
        workflow_step="knowledge", value_fields=["theories", "topics", "nodes"],
        node_fields="id role strength is_primary evidence_asset evidence_page evidence_page_end evidence_printed_label evidence_text".split()),
    "work_relations": _book("相关著作与读者关联栏", "relations", "relations",
        "读者页按公开作者、主题、理论或概念匹配相关著作。不能把自动匹配写为学术承继或直接覆盖推荐结果。",
        mode="read_only", sections=[
            {"key": k, "label": label, "page": page} for k, label, page in (
                ("versions", "版本信息", "versions"), ("chapters", "章节预览", "outline"),
                ("scholars", "相关学者", "scholars"), ("related", "相关著作", "work_relations"),
                ("concepts", "相关概念", "work_knowledge"), ("topics", "相关专题", "recommendation"),
                ("paths", "学习路径", "reading_path"), ("citation", "研究资料", "claims"))]),
    "scholars": _page("相关学者与人物消歧", "scholars", "work", "scholars contributors",
        "责任者 person_id 与学者档案 ID 分开。查人名、异名和生卒年，缺少档案时不得猜 ID。",
        mode="read_only", route=_WORK + "#scholars", admin_route="/admin/people"),
    "scholar_profile": _page("学者档案", "scholars", "scholar_profile",
        "slug person short_description affiliations key_concerns timeline featured_quote quote_source curation portrait_selection",
        "先核对作品署名和学者身份。引语要有出处，代表原文与人物关系分别使用独立草稿。",
        route=_SCHOLAR, admin_route=_PERSON,
        object_fields={"person": "preferred_name original_name aliases birth_year death_year biography name_variants".split(),
                       "curation": "biographical_materials profile_prose essential_work_ids recommended_work_ids".split()},
        sections=_sections(_SCHOLAR, ("overview", "概览", "scholar_profile"), ("sources", "人物简介", "scholar_profile"),
            ("works", "主要作品", "scholar_profile"), ("concepts", "核心概念", "knowledge_node"),
            ("questions", "理论问题", "knowledge_node"), ("timeline", "生平与时间线", "scholar_profile"),
            ("relations", "相关争论与学者", "scholar_relations"), ("topics", "专题", "topic"),
            ("paths", "专题与阅读路径", "reading_path"), ("evidence", "代表原文", "evidence"))),
    "scholar_relations": _page("学术承继、争论与人物关系", "relations", "scholar_relation",
        "source_scholar target_scholar relation_type direction summary source source_anchor",
        "既有关系按关系 ID 读取。新增时核清方向与依据，至少一端关联本书责任者。若选原文锚点须绑定有效修订。",
        operation="scholar_relation", route=_SCHOLAR + "/relations", admin_route=_PERSON + "/relations",
        object_fields={"source_anchor": ["span_id", "document_revision_id"]}),
    "knowledge_node": _node("知识节点、争论与研究问题", "按规范节点 ID 读取。节点类型决定可见栏目，新增需另用 node_create 并查重。"),
    "concept": _node("概念详情", "概念别名页转入规范知识节点。定义和边界可拟稿，逐作者的概念用法另需馆藏原文。"),
    "theory": _node("理论传统与学术流派", "此处编辑规范理论传统节点。基本命题与导读可拟稿，带原文的观点另走证据流程。"),
    "knowledge_relation": _page("理论及知识节点之间的关系", "relations", "knowledge_relation",
        "source_node target_node relation_type direction description evidence_source evidence_span source_document_revision confidence",
        "核实起点、终点、关系和出处。至少一端需与授权作品有关，新增另用 knowledge_relation_create。",
        create_operation="knowledge_relation_create", route=_NODE + "/relations", admin_route="/admin/theories/relations"),
    "graph": _page("知识图谱", "relations", "knowledge_relation", "source_node target_node relation_type direction",
        "图谱呈现已发布关系。修订节点或关系草稿，不直接改动读者图谱。", mode="read_only",
        route="/theories/graph", admin_route="/admin/theories/relations"),
    "timeline_event": _page("理论发展与学科史事件", "relations", "timeline_event",
        "title description image event_type start_year end_year date_label date_precision orientation source evidence_asset "
        "evidence_page evidence_printed_label evidence_text confidence display_order discipline theory_school subdiscipline "
        "scholar work subject_edition timeline_relations editorial_details start_date end_date",
        "只编辑范围内既有事件。书目可供研究某时段，不能据此断言该书参与该事件。",
        route="/theories/events/{event_id}", admin_route="/admin/theories/timeline"),
    "topic": _page("研究主题与专题导读", "knowledge", "topic",
        "name parent image_selection curation_level slug search_aliases description problem_statement core_questions "
        "research_dimensions methods formation_context key_concepts timeline curation discipline_relations theory_relations subdiscipline_relations",
        "主题材料按真实对象关联。主题正文、荐书期次与研究文章分别维护，原文线索另走证据流程。",
        route=_TOPIC, admin_route=_TOPIC_EDIT,
        object_fields={"curation": ("question_node_ids debate_node_ids concept_node_ids edition_ids foundational_edition_ids "
                                    "disputed_edition_ids related_scholar_ids reading_path_ids issue_ids").split()},
        sections=_sections(_TOPIC, ("overview", "导读", "topic"), ("questions", "核心问题", "topic"),
            ("works", "相关作品", "topic"), ("scholars", "相关学者", "topic"), ("concepts", "核心概念", "topic"),
            ("articles", "策划文章", "topic_articles"), ("paths", "研究路径", "topic"),
            ("evidence", "原文线索", "evidence"), ("history", "形成与发展", "topic"),
            ("dimensions", "研究维度", "topic"), ("methods", "研究方法", "topic"),
            ("timeline", "概念时间线", "topic"), ("subdisciplines", "相关子学科", "topic"),
            ("theory-schools", "关联理论流派", "topic"))),
    "reading_path": _page("阅读路径、阶段与材料", "reading_paths", "reading_path",
        "title slug introduction learning_goal primary_discipline audience difficulty estimated_reading estimated_weeks "
        "prerequisite topics learning_questions related_debate_ids curator_note credits sort_order stage_groups image_selection",
        "按已关联的路径 ID 修订，保留所有阶段和材料。章节与页段须核原文。材料的 status 不可提交，含撤回条目时交由网站维护阶段。",
        route=_PATH, admin_route="/admin/theories/reading-paths",
        object_fields={
            "stage_groups": "id name description position estimated_reading learning_questions related_debate_ids items".split(),
            "stage_groups.items": ("id node work recommendation_reason prerequisite editorial_note position is_required "
                                   "learning_goal dependencies material_kind edition asset document_revision chapter_title "
                                   "page_start page_end printed_page_label substitute_edition_ids").split(),
            "stage_groups.items.dependencies": ["item_id", "kind", "reason"],
        },
        sections=[{"key": k, "label": title, "page": "reading_path"} for k, title in (
            ("route", "阅读路线"), ("questions", "学习问题"), ("debates", "相关争论"),
            ("next", "下一阶段"), ("curation", "策划说明"))]),
    "upload": _page("新增文献上传", "bibliography", "work", "request_id files policy",
        "沿原上传批次处理，以回执取得作品与版本 ID。上传成功不代表已完成识别、策展或发布。",
        mode="upload", tool="stl_prepare_uploads", workflow_step="file", admin_route="/admin/uploads"),
    "files": _page("原件与版本文件", "bibliography", "work", "assets edition_id",
        "读取当前规范文件及有效修订。替换扫描件、补卷或版本归属由文件工作区处理。",
        mode="admin_only", workflow_step="file", admin_route="/admin/library/works/{work_id}/files"),
    "reader": _book("正文与阅读设置", "bibliography", "reader",
        "仅可拟定当前版本的 reader.edition_id 和 reader.values 阅读呈现策略。正文、权限和文件由原工作区管理。",
        workflow_step="reader", value_fields=["reader_rendition_policy"]),
    "outline": _page("章节目录与阅读跳转", "editorial", "work", "assets",
        "读者章节预览依赖所选版本目录。工作上下文只有文件线索，目录校准在管理端完成。",
        mode="admin_only", admin_route=_FILE + "/outline", route=_WORK),
    "page_mapping": _page("印刷页与 PDF 页序校准", "evidence", "work", "assets",
        "按文件 ID 进入原工作区，未确认的印刷页码不得用 PDF 页序代替。",
        mode="admin_only", admin_route=_FILE + "/page-mapping"),
    "ocr": _page("正文识别与修订", "evidence", "work", "assets",
        "核对文字页数与有效正文修订。取证操作不会启动 OCR 或修改正文。",
        mode="admin_only", admin_route=_FILE + "/ocr"),
    "research": _page("馆藏原文检索与阅读", "evidence", "work", "edition_id document_revision_id query pages limit offset",
        "按版本检索或定向取页。未命中不代表不存在论述，片段不能冒充整页。观点检索另需读者登录。",
        mode="read_only", tool="stl_read_sources", route="/reader/{asset_id}",
        sections=[{"key": "opinions", "label": "观点检索", "route": "/explore/opinions", "page": "research"},
                  {"key": "semantic", "label": "单书观点结果", "route": "/explore/semantic/{work_id}?q={query}", "page": "research"},
                  {"key": "evidence", "label": "原文证据", "route": "/explore/evidence", "page": "research"}]),
    "claims": _page("研究资料中的核心观点、主要批评和主要回应", "evidence", "work",
        "candidate_id proposition kind",
        "读取 candidates.claims 和 claims。仅采用已有、有效且有证据的候选，使用候选 edit_version。公开还须审核、有效馆藏原文与生效目录快照。",
        mode="evidence", operation="claim_candidate", route=_WORK + "#citation", admin_route=_EDIT),
    "evidence": _page("学者、主题与知识节点原文编排", "evidence", "evidence_curation", "items",
        "按所属对象 ID 和 kind 读取。写入时 target_type 用 node、topic 或 scholar。只选有效 EvidenceSpan，不改引文与定位。",
        mode="evidence", operation="evidence_curation", kinds=["node", "topic", "scholar"],
        item_fields="id source_type source_id group_title reason order".split(),
        admin_route="/admin/preview/evidence/{object_type}/{object_id}"),
    "concept_usage": _page("原词、译义与概念用法", "evidence", "concept_usage",
        "action source_revision_id item item_id concept_usage provenance",
        "按节点 ID 读取，写入 target_type 用 node。新增用法须引用含有原词的有效原文。只可更新有同一机器回执且未经人工改动的条目。",
        mode="evidence", operation="concept_usage", schema_version=2, route=_NODE + "/usages",
        admin_route="/admin/content/node/{node_id}"),
    "knowledge_source": _page("正文修订的知识编纂候选", "evidence", "knowledge_source",
        "document_revision_id proposals provenance",
        "按实际 DocumentRevision ID 读取，不能填 kind。逐字核对来源片段及偏移，仅形成待审候选。",
        mode="evidence", operation="knowledge_draft", schema_version=2, admin_route="/admin/knowledge"),
    "media": _book("封面与推荐配图", "media",
        "cover cover_rendition recommendation_image recommendation_rendition",
        "仅按原字段契约引用已核实媒体。外链不能直接充当素材，新增、版权、裁切和展示用途由媒体工作区处理。"),
    "media_library": _page("媒体库、人物肖像与栏目图片", "media", "work scholar_profile knowledge_node topic",
        "portrait_selection image_selection",
        "媒体库上传和用途核定在管理端完成。已有图的选择分别在学者档案和对应知识对象上修订。",
        mode="admin_only", admin_route="/admin/media"),
    "curation": _book("本书策展登记", "editorial", "reading_path_placements recommendation_placements curated_claims skipped",
        "读取 data.curation。各项使用对应路径、推荐、观点工作区，不整组回写 curation。", mode="read_only", workflow_step="curation"),
    "editorial": _book("作品精选建议", "editorial", "is_featured",
        "仅为作品精选字段的候选修改。不能代替实际版位安排、策划文章或正式发布。"),
    "recommendation": _page("推荐期次与专题书单", "editorial", "work", "recommendation_placements",
        "核对本书推荐位置。独立期次、专题文案、封面和顺序在网站编辑器维护。",
        mode="admin_only", route="/recommendations/{slug}", admin_route="/admin/recommendations"),
    "topic_articles": _page("独立策划文章与版位", "editorial", "topic", "curation",
        "主题可关联已有期次。独立文章和版位由原工作区维护，不能作为普通主题字段提交。",
        mode="admin_only", route=_TOPIC + "/articles", admin_route="/admin/content"),
    "previews": _page("待审预览", "editorial", "work", "drafts edit_version review_url",
        "保存回执与网页预览须分别核对。预览不改变正式内容。",
        mode="read_only", admin_route="/admin/preview/works/{edition_id}"),
    "publication": _page("审核、发布与检索状态", "editorial", "work",
        "workflow field_locks drafts write_allowed",
        "以工作流和原计划回执为准。机器无权发布、确认、合并、解除人工锁或更改正式状态。",
        mode="admin_only", tool="stl_get_operation_status", workflow_step="publication", admin_route="/admin/publication"),
}
