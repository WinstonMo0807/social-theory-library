"""Prepare one-book, staged Hermes recovery from immutable full-corpus lineage."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from uuid import UUID, uuid4, uuid5

from candidate_endpoint import configuration
from candidate_run_state import write_receipt
from hermes_candidate import parent_lineage
from run_candidate_corpus import LAB, load_inputs


def prepare(config_path, batch_path, batch_sha, bindings_path, bindings_sha, parent_report, upload_path, upload_sha,
            recovery_reason=None):
    config = configuration(config_path)
    batch, bindings, refs = load_inputs(batch_path, batch_sha, bindings_path, bindings_sha)
    parent = parent_lineage(parent_report, None, recovery_reason or
        '原九工具会话保存；写操作schema和任务分阶段说明已修正，需新会话加载新工具合同。')
    from run_candidate_corpus import read_ref
    upload, upload_ref = read_ref(upload_path, upload_sha)
    upload_payload = {'request_id': upload['request_id'],
        'files': [{k: row[k] for k in ('name', 'size')} for row in upload['files']], 'policy': upload['policy']}
    first = batch['entries'][0]
    bound = bindings[first['source']['edition_id']]
    source = bound.get('candidate_source', first['source'])
    namespace = UUID(batch['batch_id'])
    # Keep the candidate identifiers used in the failed original task pack.
    ids = {key: str(uuid5(namespace, 'hermes-native:'+source['edition_id']+':'+key))
        for key in ('assertion', 'wiki', 'block')}
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'api'))
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings', DATABASE_URL='sqlite:///:memory:', MAC_INTELLIGENCE_ENABLED='false')
    from unittest.mock import patch
    from django.db.backends.base.base import BaseDatabaseWrapper
    def deny(*args, **kwargs):
        raise RuntimeError('Offline task preparation must not connect to a database')
    with patch.object(BaseDatabaseWrapper, 'ensure_connection', deny):
        import django
        django.setup()
        from catalog.services.intelligence_social import CODEBOOK, CODEBOOK_IDENTITY, schema
        social_schema = schema()
    common = ('这是原全馆57作品/58版本任务的首书接续。全部固定请求和来源留在原批次账本；本阶段只处理下述版本，不声称全书/全馆完成。\n'
        '批次引用：'+json.dumps(refs, ensure_ascii=False)+'\n'
        '当前唯一版本：'+json.dumps({k: source[k] for k in ('title','work_id','edition_id','document_revision_id')}, ensure_ascii=False)+'\n'
        '原稳定候选ID：'+json.dumps(ids, ensure_ascii=False)+'\n'
        '仅使用九个STL工具。全部学术正文由你根据本次读到的原文生成，没有预填答案。未知归属保留疑问。只形成待审候选，不发布或确认。\n'
        '原plan存在先按真实plan_id查询续做；无plan才prepare。requirements逐项覆盖：'+', '.join(config['required_sections'])+'，未核实为pending并说明原因。\n')
    tasks = {
        '01-read-and-prepare.txt': (
            '依次按需search核对本书，首先get_curation_context使用以下结构参数（它们是对象身份，不是工具结果）：'
            +json.dumps({'targets': [{'type': 'knowledge_source', 'id': source['document_revision_id']}]}, ensure_ascii=False)
            +'。必须实际取得成功上下文及edit_version，再read_sources读取固定修订的实质正文和必要相邻上下文、resolve_entities查已读人物与术语。\n'
            '本阶段只准备knowledge_draft，其编辑版本来自knowledge_source。作品身份用search核对；work全量上下文包含无关候选与锁清单，本阶段无需请求。11栏目中未核实项仍标pending并逐项说明，不称已核实或删去要求。\n'
            'read_sources先按query或单页、limit=1定向读取；仅补当前判断尚缺的证据。同一筛选用返回next_offset，不改变pages后沿用旧offset，不同时请求重叠页组和片段组。不要读取其他作品凑完成数。\n'
            '读knowledge_source返回的edit_version后，准备一项knowledge_draft/schema_version=2，key=corpus-first-knowledge，work_id按上述固定值。expected_version逐字复制edit_version。省略target_type/target_id，不能填null。\n'
            'data只有document_revision_id/proposals/provenance。operations、proposals、requirements直接用JSON数组，不转成字符串。proposals为两个独立对象：assertion与引用它的wiki_patch；各自只有id/kind/payload/dependencies。证据不足可拒判，不伪造候选。\n'
            'assertion.payload保留text/predicate/expression/category/direction/conditions/participants/evidence/social_context。expression限author_claim/direct_quote/paraphrase/criticized_claim/editorial_judgment；direction为directed或undirected。未知实体不造UUID，条件及说话者依据原文。evidence每项含segments和stance；工具返回page/start_offset/text，segments.page_number取page、start取start_offset加引文在text中的实际起点、end=start+len(exact)，exact逐字取自text；不要猜偏移或将has_more_text视为完整原文。\n'
            'wiki_patch.payload含operation=add/work_id/block_id/block；block含type=analysis/text/references，引用格式为{"type":"assertion","id":{"change_item":"本批真实assertion候选UUID"}}；dependencies是仅含该UUID的字符串数组，不是对象数组。\n'
            '完整准备参数一次提交stl_prepare_changes。若失败，按明确错误检查契约；不要重发相同错误，不把空数据提交当成功。此阶段到真实plan_id/digest和差异为止，不save。\n'
            '社会语义编码手册：'+json.dumps(CODEBOOK, ensure_ascii=False, separators=(',',':'))+'\n'
            'social_context完整schema：'+json.dumps(social_schema, ensure_ascii=False, separators=(',',':'))),
        '02-save-original-plan.txt': (
            '在本次真实恢复会话继续。先按上一轮真实plan_id查询operation_status并核对原digest/来源/冲突。待保存时仅save_drafts原plan_id/digest一次，再查状态。已有成功回执直接复用，无原plan就报告未完成，不能新prepare同一写入。'),
        '03-replay-original-plan.txt': (
            '继续原会话，查询原plan，重放save_drafts同一plan_id/digest，再查询原回执及knowledge_source上下文。保持原候选ID。只报告实际结果；幂等是否没有新增审计/修订由验收端核权威库，不由你推断。'),
        '04-original-upload-status.txt': (
            '继续原会话核对原真实PDF上传。先get_ingestion_status查询下述原request_id，prepare_uploads原样重放同一request_id/files/policy，再get_ingestion_status。字节此前已由可信客户端上传，不能重传、改request或建第二批。重复拦截按实际结果报告，不等于新索引完成。\n'
            +json.dumps(upload_payload, ensure_ascii=False)),
    }
    folder = LAB/('c-hermes-book-recovery-'+str(uuid4()))
    folder.mkdir(mode=0o700)
    records = []
    for name, body in tasks.items():
        seed = common+body
        provenance = {'model_artifact':config['model_artifact'], 'prompt_version':'hermes-book-recovery-v2',
            'codebook_version':CODEBOOK_IDENTITY['version'], 'input_hash':hashlib.sha256(seed.encode()).hexdigest()}
        text = seed+'\n本轮data.provenance：'+json.dumps(provenance)+'。input_hash是caller_declared任务摘要，完整模型输入另由真实日志核对。\n'
        if len(text)>24000:
            raise ValueError('Task exceeds existing Hermes input limit')
        path=folder/name
        with path.open('x') as stream:stream.write(text)
        path.chmod(0o400)
        records.append({'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'characters':len(text)})
    return write_receipt(LAB,'hermes-book-recovery-taskpack',{'kind':'offline_staged_recovery_not_execution',
        'parent':parent,'batch':refs['batch'],'bindings':refs['bindings'],'first_edition_id':source['edition_id'],
        'all_58_requests_preserved':True,'stable_proposal_ids':ids,'tasks':records,'model_artifact':config['model_artifact'],
        'original_upload_receipt':upload_ref,
        'schema_version':'knowledge_draft.v2','model_called':False,'database_connected':False,
        'nine_tool_acceptance':'All nine require actual tool receipts, original-plan idempotency and source/semantic review; this task pack is not a pass.'})


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',required=True)
    parser.add_argument('--batch',required=True);parser.add_argument('--batch-sha256',required=True)
    parser.add_argument('--bindings',required=True);parser.add_argument('--bindings-sha256',required=True)
    parser.add_argument('--parent-report',required=True)
    parser.add_argument('--recovery-reason')
    parser.add_argument('--upload-receipt',required=True);parser.add_argument('--upload-sha256',required=True)
    a=parser.parse_args()
    print(json.dumps(prepare(a.config,a.batch,a.batch_sha256,a.bindings,a.bindings_sha256,a.parent_report,
        a.upload_receipt,a.upload_sha256,a.recovery_reason),ensure_ascii=False))
