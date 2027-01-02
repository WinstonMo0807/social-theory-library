"use client";

import { confirmAction } from "@/lib/ui-dialog";


import { LoadingState } from "@/components/ui/loading-state";
import { createRequestKey } from "../../lib/request-key";
import Link from "next/link";
import { Check, Columns3, Maximize2, Minimize2, Image as ImageIcon, ArrowLeft, BookOpen, Eye, MoreHorizontal, PanelLeft, Settings2, X, Pencil, Feather, History } from "lucide-react";
import { safeAdminHref } from "@/lib/admin-route-context";
import { Drawer } from "@/components/ui/dialog";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { apiRequest, getServerSessionCredential } from "@/lib/api";
import { DraftConflict } from "@/components/admin/curation/draft-conflict";
import type { RecommendationIssue, IssueItem } from "@/lib/api/recommendation-issues.types";
import { IssuePublicationReview, type IssuePublicationCheck } from "./curation/issue-publication-review";
import { IssueAtlas } from "./curation/issue-atlas";
import { EditorialImage } from "@/components/public/editorial-directory";
import { IssueProof } from "./curation/issue-proof";
import { IssueNavigator } from "./curation/issue-navigator";
import { insertRelative } from "./curation/issue-desk";
import ui from "./curation/issue-desk.module.css";
import { IssueHistory } from "./curation/issue-history";
import { IssueCollaboration } from "./curation/issue-collaboration";
import { IssueSuggestions } from "./curation/issue-suggestions";
import { IssueCuratorCard } from "./curation/issue-curator-card";
import { IssueSelectionWorkbench } from "./curation/issue-selection-workbench";
import { useIssueDraft, type IssueDraft } from "./curation/use-issue-draft";
import styles from "./curation/issue-editor.module.css";
import { InlineMediaPicker } from "@/components/admin/curation/inline-media-picker";
import { EntityPicker } from "@/components/admin/forms/workflow-fields";
import { useAdminSession, hasAdminCapability } from "@/lib/admin-session";
import { ArticleMetadataFields, emptyArticleMetadata } from "./curation/article-metadata-fields";
import { ArticleCommentReview } from "./curation/article-comment-review";
import { ArticleBodyFields } from "./curation/article-body-fields";

type EditionOption = { id: string; label?: string; publication?: { public_state?: string; catalog_revision_active?: boolean; publicly_visible?: boolean; editorial_state?: string } };

function EditionSelect({ workId, value, onChange, mode, disabled = false }: { workId: string; value: string; onChange: (value: string) => void; mode: "published" | "draft"; disabled?: boolean }) {
  const [rows, setRows] = useState<EditionOption[]>([]), [error, setError] = useState(""), [loading, setLoading] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    queueMicrotask(()=>{if(!controller.signal.aborted){setRows([]);setError("");setLoading(Boolean(workId));}});
    if (!workId) return () => controller.abort();
    void (async () => {
      const editions: EditionOption[] = [];
      let page = 1, pages = 1;
      do {
        const result = await apiRequest<{ results: EditionOption[]; total_pages: number }>(`/catalog/admin/library/works/?view=editions&work_id=${encodeURIComponent(workId)}&page=${page}`, { signal: controller.signal }, getServerSessionCredential());
        editions.push(...result.results); pages = result.total_pages; page += 1;
      } while (page <= pages && !controller.signal.aborted);
      if (!controller.signal.aborted) setRows(editions.filter(row => mode === "published" ? row.publication?.public_state === "published" && row.publication.catalog_revision_active === true : row.publication?.catalog_revision_active !== true && ["draft", "ready"].includes(row.publication?.editorial_state || "")));
    })().catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "版本读取失败。"); }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [workId, mode]);
  return <label>{mode === "published" ? "准确的已公开出版版本" : "已有非公开草稿版本"}<select data-stl-select value={value} disabled={disabled || loading || !workId} onChange={event => onChange(event.target.value)}><option value="">{loading ? "正在读取出版版本…" : "请选择具体出版版本"}</option>{rows.map(row => <option key={row.id} value={row.id}>{row.label || "出版信息待补"}</option>)}</select>{error ? <span role="alert">{error}</span> : !loading && workId && !rows.length ? <span>当前作品没有符合条件的出版版本。</span> : null}</label>;
}

function ItemFields({ item, change, remove, onLink, canLink }: { item: IssueItem; change: (item: IssueItem) => void; remove: () => void; onLink: (workId: string, editionId: string) => void; canLink: boolean }) {
  const [linkWork, setLinkWork] = useState<{id:string;name:string}|null>(null), [linkEdition, setLinkEdition] = useState(""), [confirmed, setConfirmed] = useState(false);
  const savedPlan = Boolean(item.cataloging_session_id);
  const text = (key: "title" | "authors" | "version_note" | "isbn" | "doi", label: string) => <label>{label}<input value={item[key] || ""} onChange={event => change({ ...item, [key]: event.target.value })} /></label>;
  return <div className="issue-item-fields"><label>推荐类型<select data-stl-select value={item.kind} disabled={savedPlan} onChange={event => change({ ...item, kind: event.target.value as IssueItem["kind"], work_id: null, edition_id: null })}><option value="catalog">已有馆藏</option><option value="planned">计划上架</option></select></label>
    {!savedPlan ? <><EntityPicker label={item.kind === "planned" ? "复用已有非公开计划书目（可选）" : "选择已公开馆藏"} endpoint={`/catalog/admin/library/works/?view=${item.kind === "planned" ? "draft" : "published"}`} queryParam="q" nameField="title" values={item.work_id ? [{ id: item.work_id, name: item.title }] : []} onChange={values => { const value = values.at(-1); change({ ...item, work_id: value?.id || null, edition_id: null, title: value?.name || item.title }); }} />
    {item.work_id ? <EditionSelect workId={item.work_id} value={item.edition_id || ""} mode={item.kind === "planned" ? "draft" : "published"} onChange={editionId => change({ ...item, edition_id: editionId || null })} /> : null}</> : <p>这条计划已有书目。关联馆藏后，原计划和推荐文字保留。</p>}
    {text("title", "题名")}{text("authors", "作者署名")}{text("version_note", "版本说明")}{text("isbn", "ISBN（有依据时填写）")}{text("doi", "DOI（有依据时填写）")}
    <label>逐项推介语<textarea rows={5} value={item.note} onChange={event => change({ ...item, note: event.target.value })} /></label>
    {item.cataloging_session_id ? <Link target="_blank" rel="noopener" href={`/admin/cataloging/${item.cataloging_session_id}`}>完善这条计划书目 ↗</Link> : item.work_id ? <Link target="_blank" rel="noopener" href={`/admin/library/works/${item.work_id}${item.edition_id ? `?edition=${item.edition_id}` : ""}`}>打开馆藏工作页 ↗</Link> : <p>{item.kind === "planned" ? "保存本期草稿时会建立可跟进的最小计划书目，不创建空白 PDF。" : "请先选择已公开馆藏和准确的出版版本。"}</p>}
    {item.match_candidates?.length ? <section className="issue-plan-matches"><h3>发现相同标识符的已上架版本</h3><p>请比较下列版次与本期所荐版本。确认后只建立馆藏关联，保留本期原文和推介语。</p>{item.match_candidates.map(match => <article key={match.edition_id}><strong>{match.title}</strong><p>{match.version_label || "版次未详"} · {match.publication_year || "年份未详"}</p><button type="button" className="button secondary" disabled={!canLink || item.linked_edition_id === match.edition_id} onClick={() => onLink(match.work_id, match.edition_id)}>{item.linked_edition_id === match.edition_id ? "已关联此版本" : "版本已核对，关联此馆藏"}</button></article>)}</section> : null}
    {savedPlan ? <section className="issue-plan-manual-link"><h3>手动关联已上架馆藏</h3><p>找不到 ISBN 或 DOI 候选时，可以选择作品并核对具体出版版本。这项操作保留本期题名、署名与推介原文。</p><EntityPicker label="查找已公开作品" endpoint="/catalog/admin/library/works/?view=published" queryParam="q" nameField="title" values={linkWork ? [linkWork] : []} onChange={values => { const selected=values.at(-1); setLinkWork(selected?.id ? {id:selected.id,name:selected.name} : null); setLinkEdition(""); setConfirmed(false); }} />{linkWork ? <EditionSelect workId={linkWork.id} value={linkEdition} mode="published" onChange={value => { setLinkEdition(value); setConfirmed(false); }} /> : null}<label className="switch-row"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} disabled={!linkEdition} />我已核对本期所荐作品和这个出版版本</label><button type="button" className="button secondary" disabled={!canLink || !linkWork || !linkEdition || !confirmed || item.linked_edition_id === linkEdition} onClick={() => { if (linkWork && confirmed) onLink(linkWork.id, linkEdition); }}>确认关联这个出版版本</button>{!canLink ? <p>请先保存本期当前修改，再确认关联。</p> : null}{item.linked_edition_id ? <p>已经关联公开版本；本期原计划文字保持不变。</p> : null}</section> : null}
    <button type="button" className="button secondary" onClick={remove}>从本期移除（保留馆藏）</button>
  </div>;
}
export function RecommendationIssueEditor({ issueId, fullPreview = false }: { issueId: string; fullPreview?: boolean }) {
  const user = useAdminSession();
  return <IssueEditorSession key={`${user?.id || "anonymous"}:${issueId}:${fullPreview}`} issueId={issueId} fullPreview={fullPreview}/>;
}
function IssueEditorSession({ issueId, fullPreview }: { issueId: string; fullPreview: boolean }) {
  const params=useSearchParams();
  const [historyRevision,setHistoryRevision]=useState(()=>{
    const value=params.get("history")||"";
    return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)?value:"";
  });
  const user = useAdminSession();
  const editor=useIssueDraft(issueId,user ? String(user.id) : "",false);
  const {draft,dirty,busy,initialError,message,conflict,update}=editor;
  const [active,setActive]=useState("body"),[selected,setSelected]=useState(0),[selectedBlock,setSelectedBlock]=useState(()=>params.get("block")||"");
  const [pane,setPane]=useState("edit"),[rail,setRail]=useState<boolean|null>(null),[history,setHistory]=useState(Boolean(historyRevision)),[suggestions,setSuggestions]=useState(false);
  const [focus,setFocus]=useState(true);
  function closeHistory(){setHistory(false);setHistoryRevision("");}
  const [publicationReview,setPublicationReview]=useState(fullPreview);
  const [materials,setMaterials]=useState(()=>params.get("tab")==="selection" && hasAdminCapability(user,"can_edit_metadata")),[assistantPending,setAssistantPending]=useState(false),[assistantReviewDirty,setAssistantReviewDirty]=useState(false);
  const [assistantRecoveryReady,setAssistantRecoveryReady]=useState(false);
  useEffect(()=>{
    let active=true;
    queueMicrotask(()=>{if(!active)return;try{
      if(user&&hasAdminCapability(user,"can_edit_metadata")&&sessionStorage.getItem(`stl-assistance-command:${user.id}:${issueId}`)){setAssistantPending(true);setMaterials(true);setPublicationReview(false);}
    }catch{/* The assistant itself explains unavailable recovery storage before new commands. */}
    setAssistantRecoveryReady(true);});
    return()=>{active=false;};
  },[user,issueId]);
  const loaded=Boolean(draft);
  useEffect(()=>{
    if (!loaded || !selectedBlock || materials || publicationReview || pane==="atlas") return;
    const frame=requestAnimationFrame(()=>document.getElementById((pane==="edit"?"editor-block-":"proof-block-")+selectedBlock)?.scrollIntoView({block:"nearest"}));
    return ()=>cancelAnimationFrame(frame);
  },[loaded,selectedBlock,materials,pane,publicationReview]);
  const canEdit=hasAdminCapability(user,"can_edit_metadata")&&!draft?.project_archived;
  if(!assistantRecoveryReady)return <LoadingState role="status">正在核对原助手操作…</LoadingState>;
  if (!draft) return <section className="admin-panel" aria-busy={!initialError}><p role={initialError ? "alert" : "status"}>{initialError || "正在读取本期草稿…"}</p>{initialError ? <button type="button" className="button secondary" onClick={editor.retryLoad}>重试读取</button> : null}<p><Link href="/admin/recommendations">返回策划项目与文章</Link></p></section>;
  const previewDraft: RecommendationIssue = { ...draft, curator: { name: draft.public_byline, role: draft.public_byline ? draft.article_metadata?.curator_role || "" : "", affiliation: draft.public_byline ? draft.article_metadata?.curator_affiliation || "" : "", portrait_url: draft.public_byline ? draft.curator?.portrait_url || "" : "" } };

  const field = (key: "title" | "slug" | "issue_label" | "public_byline", label: string) => <label>{label}<input readOnly={key === "slug"} value={draft[key]} onChange={event => update({ [key]: event.target.value })} /></label>;
  const canPublish = hasAdminCapability(user, "can_publish_authority")&&!draft.project_archived;
  function linkItem(workId:string,editionId:string) {
    if(!draft || !draft.items[selected]?.id)return;
    void editor.command(`items/${draft.items[selected].id}/link/`,{edit_version:draft.edit_version,work_id:workId,edition_id:editionId,confirm_version:true},"已关联所确认的馆藏版本，本期推介文字保持不变。");
  }
  function moveItem(index: number, direction: number) { const items = [...draft!.items]; const destination = index + direction; if (destination < 0 || destination >= items.length) return; [items[index], items[destination]] = [items[destination], items[index]]; update({ items: items.map((item, position) => ({ ...item, position })) }); setSelected(destination); }
  async function leaveMaterials(){if(assistantPending)return false;if(assistantReviewDirty&&!(await confirmAction("尚有未采用的审阅修改，返回文章会放弃这些修改。是否继续？")))return false;setMaterials(false);return true;}
  async function focusBlock(id:string) {if(editor.composing)return;if(materials&&!(await leaveMaterials()))return;setSelectedBlock(id);setActive("body");setPane("edit");setRailOnNarrow(false);requestAnimationFrame(()=>document.getElementById(`editor-block-${id}`)?.scrollIntoView({block:"nearest",behavior:"auto"}));}
  function locatePublication(row:IssuePublicationCheck) {
    setPublicationReview(false);setActive(["identity","items","cover","schedule"].includes(row.section)?row.section:"body");setPane("edit");
    if(row.block_id)focusBlock(row.block_id);
    if(row.item_id){const index=draft!.items.findIndex(item=>item.id===row.item_id);if(index>=0)setSelected(index);}
  }
  if(publicationReview)return <><IssuePublicationReview editor={editor} onLocate={locatePublication} onBack={()=>setPublicationReview(false)} onHistory={()=>setHistory(true)}/>{history?<IssueHistory issueId={issueId} initialRevision={historyRevision} request={editor.request} onClose={closeHistory} canRestore={canEdit&&!editor.disabled&&!dirty&&!conflict} onRestore={value=>{editor.restoreHistory(value);setPublicationReview(false);}}/>:null}</>;
  const back = safeAdminHref(params.get("return_to"),draft.project_id?"/admin/recommendations?project="+draft.project_id:"/admin/recommendations?view=legacy");
  const locked = assistantPending || editor.disabled || editor.composing || conflict;
  const settings = [["identity","文章信息与署名"],["cover","主图与图片出处"],["items","相关材料"],["schedule","展示与发布"]];
  const section = draft.body_blocks.find(row=>row.id===selectedBlock);
  const length = draft.body_blocks.reduce((sum,b)=>sum+Array.from(b.text.replace(/\s/g,"")).length,0);
  function setRailOnNarrow(open:boolean){
    if((document.getElementById("issue-writing-surface")?.clientWidth ?? window.innerWidth) < 840)setRail(open);
  }
  function switchView(mode:string) {
    if (editor.composing) return;
    setRailOnNarrow(false);
    setPane(mode);
    if (mode==="atlas" || (pane==="atlas"&&!selectedBlock)) window.scrollTo({top:0,behavior:"instant"});
  }
  function selectMaterials() {
    if(!canEdit || locked)return;
    setSuggestions(false);
    setMaterials(true);
    window.scrollTo({top:0});
  }
  function closeSettings(){if(!editor.composing)setActive("body");}
  function saveDraft(){if(canEdit && !locked && dirty)void editor.save();}
  return <div className={styles.editor+" "+ui.desk} data-focus={focus||undefined} data-editor-mode={materials?"selection":"article"}
    onCompositionStartCapture={()=>editor.setComposing(true)} onCompositionEndCapture={()=>editor.setComposing(false)}
    onKeyDownCapture={e=>{
      if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s" && !e.nativeEvent.isComposing){
        e.preventDefault();saveDraft();
      }
    }}>
    <header className={ui.bar}>
      <div className={ui.identity}>
        <Link href={back} aria-label="返回策划项目与文章" title="返回策划项目与文章"><ArrowLeft size={18}/></Link>
        <h1>{materials?"策划选材与智能助手":"特别策划"}</h1>
        {!materials&&draft.issue_label?<span className={ui.edition}>{draft.issue_label.replace(/^特别策划\s*(?=第)/,"")}</span>:null}
        <span role="status" className={ui.state} data-dirty={dirty || undefined}>
          {!busy&&!dirty&&!editor.pending&&!editor.recovery?<Check size={14}/>:null}
          {busy?"正在处理…":editor.pending?"保存待核对":editor.recovery?"待恢复":dirty?"未保存":"已保存"}
          {!dirty&&!busy&&editor.saved?.saved_at?<time dateTime={editor.saved.saved_at}>{new Date(editor.saved.saved_at).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit",hour12:false})}</time>:null}
        </span>
      </div>
      <div className={ui.actions}>
        <button type="button" className={ui.zen} aria-label={focus?"显示管理导航":"专注编辑"} title={focus?"显示管理导航":"专注编辑"} aria-pressed={focus} onClick={()=>setFocus(!focus)}>
          {focus?<Minimize2 size={17}/>:<Maximize2 size={17}/>}
        </button>
        {canEdit?<button type="button" aria-label="保存" title="保存草稿 (⌘ S / Ctrl S)" disabled={locked||!dirty} onClick={saveDraft}>保存</button>:null}
        {materials?<button className={ui.primary} type="button" disabled={assistantPending||editor.composing} onClick={()=>leaveMaterials()}>继续编辑</button>:<>
          <button className={ui.settingsAction} type="button" aria-label="文章设置" title="文章设置" onClick={()=>setActive("identity")} disabled={editor.composing}><Settings2 size={16}/><span>设置</span></button>
          <button type="button" className={ui.proofAction} disabled={editor.composing} onClick={()=>switchView(pane==="preview"?"edit":"preview")}>{pane!=="preview"?<><Eye size={16}/>预览</>:<><Pencil size={15}/>继续编辑</>}</button>
          {canPublish?<button className={ui.primary} type="button" aria-label="发布" title="先检查已保存版本" disabled={locked||dirty||!draft.has_unpublished_changes||(!draft.items.length&&!draft.body_blocks.length)} onClick={()=>setPublicationReview(true)}>发布</button>:null}
        </>}
        <details data-action-menu className={styles.more+" "+ui.menu}>
          <summary aria-label="更多编辑操作"><MoreHorizontal size={19}/></summary>
          <div data-menu-panel>
            <button type="button" disabled={locked} onClick={async()=>{if(await leaveMaterials())setPublicationReview(true);}}>发布检查</button>
            <button type="button" className={ui.mobileSuggestion} onClick={()=>setFocus(!focus)}>{focus?"显示管理导航":"专注编辑"}</button>
            {settings.map(([id,name])=><button type="button" key={id} disabled={editor.composing||assistantPending} onClick={async()=>{if(await leaveMaterials())setActive(id);}}>{name}</button>)}
            {canEdit&&!materials?<button type="button" className={ui.mobileSuggestion} disabled={locked} onClick={()=>setSuggestions(true)}>智能材料建议</button>:null}
            <button type="button" disabled={editor.composing} onClick={()=>setHistory(true)}>版本历史</button>
            <button type="button" disabled={locked} onClick={()=>void editor.recheck()}>重新核对来源</button>
            <a href={"/admin/recommendations/issues/"+issueId+"/preview"} target="_blank" rel="noopener">已保存稿预览 ↗</a>
            {canEdit?<label><input type="checkbox" checked={editor.autosave} onChange={event=>editor.setAutosave(event.target.checked)}/>停笔 10 秒后自动保存</label>:null}
            <small>未保存的输入仅暂存于本标签页。</small>
          </div>
        </details>
      </div>
    </header>
    {draft.project_archived?<p className={styles.notice}>所属项目已归档，文章和公开版本保留。请先由项目负责人恢复后再编辑或发布。</p>:null}
    {message?<p className={styles.notice} role="status">{message}</p>:null}
    {editor.storageError?<p className={styles.warning} role="alert">浏览器未能保留断线草稿，请勿刷新或关闭本页，恢复连接后手动保存。</p>:null}
    {editor.recovery?<section className={styles.warning}><h2>本标签页有尚未确认的输入</h2><p>记录于 {new Date(editor.recovery.at).toLocaleString("zh-CN")}。恢复后先核对来源与保存结果。</p><button type="button" onClick={editor.recoverLocal}>恢复本标签页输入</button><button type="button" onClick={editor.discardRecovery}>舍弃暂存，使用已保存版本</button></section>:null}
    {editor.pending&&!busy?<section className={styles.warning}><p>这次保存结果尚未确认。请先查询；重试会沿用原保存编号与原内容。</p><button type="button" onClick={()=>void editor.lookup()}>查回保存结果</button><button type="button" onClick={()=>void editor.save(false,true)}>重试原保存</button></section>:null}
    {conflict?<DraftConflict endpoint={`/catalog/admin/recommendation-issues/${issueId}/`} local={draft} loadRemote={()=>editor.request<IssueDraft>(`/catalog/admin/recommendation-issues/${issueId}/`)} onUseRemote={editor.useRemote} onKeepLocal={editor.keepLocal}/>:null}
    {draft.body_source_problems?.length?<section className={styles.warning} aria-label="待处理来源"><strong>{draft.body_source_problems.length} 个来源尚不满足公开条件</strong>{draft.body_source_problems.map((problem,index)=><p key={problem.block_id || index}>{problem.detail}<button type="button" onClick={()=>focusBlock(problem.block_id || "")}>定位区块</button></p>)}</section>:null}
    {materials&&hasAdminCapability(user,"can_edit_metadata")?<IssueSelectionWorkbench draft={draft} after={section?.id} onInserted={setSelectedBlock} owner={String(user!.id)} dirty={dirty} disabled={editor.disabled||conflict||!canEdit} pending={assistantPending} request={editor.request} auxiliary={editor.auxiliary} onApplied={editor.refreshAfterAssistance} onChange={update} onClose={()=>{leaveMaterials();}} onPending={setAssistantPending} onReviewDirty={setAssistantReviewDirty}/>:<>
      <div id="issue-writing-surface" className={ui.surface} data-view={pane} data-rail={rail??undefined}>
        <nav className={ui.tools} aria-label="编辑器视图">
          <button type="button" aria-label="结构" title="目录与出处" disabled={editor.composing} onClick={()=>{
            if (pane==="atlas") {setPane("edit");setRail(true);return;}
            const shown=Boolean(document.getElementById("issue-rail")?.getClientRects().length);
            setRail(!shown);
          }}><PanelLeft size={16}/><span>结构</span></button>
          <button type="button" className={ui.mobileOnly} disabled={editor.composing} aria-pressed={pane==="edit"} onClick={()=>switchView("edit")}>编辑</button>
          <button type="button" className={ui.mobileOnly} disabled={editor.composing} aria-pressed={pane==="preview"} onClick={()=>switchView("preview")}>预览</button>
          <button type="button" className={ui.atlasAction} aria-label="全篇编排" aria-pressed={pane==="atlas"} disabled={editor.composing}
            onClick={()=>switchView(pane==="atlas"?"edit":"atlas")}><Columns3 size={16}/>全篇编排</button>
          {canEdit?<button type="button" disabled={locked} onClick={selectMaterials} aria-label="策划选材与智能助手"><BookOpen size={16}/>选材</button>:null}
          {canEdit?<button type="button" aria-label="智能材料建议" className={ui.extended} disabled={locked} onClick={()=>setSuggestions(true)}><Feather size={15}/>材料建议</button>:null}
          {canEdit && user && !materials && !fullPreview && !publicationReview && !history && !conflict && !editor.disabled &&
            <IssueCuratorCard focusBlock={id=>void focusBlock(id)} insertIntroduction={text=>{if((!text||!draft.introduction?.trim())&&!editor.composing)update({introduction:text});}} key={issueId} draft={draft} tab={active} owner={String(user.id)} dirty={dirty}
              composing={editor.composing} changeBlock={(id,previous,next)=>{
                if(editor.composing||editor.disabled||!draft.body_blocks.some(b=>b.id===id&&b===previous))return;
                update({body_blocks:draft.body_blocks.map(b=>b===previous?next:b)});
              }}
              allowWeb={hasAdminCapability(user,"can_run_enrichment")}
              onNavigate={tab=>{if(editor.composing)return;if(tab==="selection")selectMaterials();else{setActive(tab);setPane("edit");}}} />}
          <span className={ui.stats}>{length.toLocaleString("zh-CN")} 字符　{draft.body_blocks.length} 段</span>
          <button type="button" className={ui.extended} disabled={editor.composing} onClick={()=>setHistory(true)}><History size={15}/>修订</button>
        </nav>
        {pane==="atlas"?<IssueAtlas blocks={draft.body_blocks} title={draft.title} current={selectedBlock}
          locked={!canEdit||locked} onSelect={focusBlock} onClose={()=>switchView("edit")} onChange={body_blocks=>update({body_blocks})}/>:null}
        <div className={ui.layout}>
          <aside className={ui.rail} id="issue-rail">
            <IssueNavigator blocks={draft.body_blocks} current={selectedBlock} disabled={editor.composing} onLocate={focusBlock} onOverview={()=>switchView("atlas")} view={pane}
              onStart={()=>{switchView("edit");setSelectedBlock("");requestAnimationFrame(()=>document.getElementById("desk-title")?.focus());}}/>
          </aside>
          {pane==="atlas"?null:pane==="preview"?<IssueProof issue={previewDraft} onEdit={focusBlock}/>:<section className={ui.manuscript} aria-label="编辑文章">
            <fieldset disabled={editor.disabled||!canEdit}>
              {draft.cover_url?<button type="button" className={ui.cover} aria-label="编辑文章封面" disabled={editor.composing} onClick={()=>setActive("cover")}>
                <EditorialImage src={draft.cover_url} className={ui.hero} loading="eager"/>
                <span><ImageIcon size={14}/>编辑封面</span>
              </button>:null}
              <div className={ui.lead}>
                <textarea rows={1} className={ui.title} id="desk-title" aria-label="标题" placeholder="文章标题" value={draft.title} onChange={e=>update({title:e.target.value.replace(/[\r\n]+/g," ")})} />
                <button type="button" className={ui.author} onClick={()=>setActive("identity")} disabled={editor.composing}>
                  {draft.public_byline || "填写署名"}<Pencil size={12}/>
                </button>
                <textarea className={ui.abstract} rows={3} aria-label="导语" placeholder="书写导语" maxLength={3000} value={draft.introduction} onChange={e=>update({introduction:e.target.value})}/>
                <small>{draft.introduction.length} / 3000</small>
              </div>
              <ArticleBodyFields composing={editor.composing} disabled={editor.disabled || !canEdit} onComposition={editor.setComposing} issueId={issueId} blocks={draft.body_blocks} selected={selectedBlock} onSelect={setSelectedBlock} protectedHeadings={draft.items.map(item=>item.section_id || "").filter(Boolean)} onChange={body_blocks=>update({body_blocks})}/>
            </fieldset>
          </section>}
        </div>
      </div>
      {active!=="body"?<Drawer className={ui.settings} open onRequestClose={closeSettings} aria-label="文章设置">
        <header><h2>文章设置</h2><button type="button" aria-label="返回正文" onClick={closeSettings}><X size={18}/></button></header>
        <nav className={ui.settingTabs} aria-label="文章栏目">{settings.map(([id,name])=><button type="button" key={id} aria-pressed={active===id} onClick={()=>setActive(id)} disabled={editor.composing}>{name}</button>)}</nav>
        <div className={styles.editPane}><fieldset disabled={editor.disabled || !canEdit}>
      {active === "identity" ? <>{field("issue_label", "期名或期号")}{field("title", "本期标题")}{field("slug", "固定链接名称（创建后保留）")}{field("public_byline", "公开署名")}<label>简短导语<textarea rows={5} value={draft.introduction} onChange={event => update({ introduction: event.target.value })} /></label></> : null}
      {active === "identity" ? <ArticleMetadataFields owner={Number(user!.id)} value={draft.article_metadata} onChange={article_metadata => update({ article_metadata })} onPortrait={(id, url) => update({article_metadata: {...emptyArticleMetadata, ...draft.article_metadata, curator_portrait_id:id, curator_account_id:null}, curator:{...previewDraft.curator!,portrait_url:url}})} /> : null}
      {active === "cover" ? <><InlineMediaPicker selectedRenditionId={draft.cover_rendition_id} onSelect={(id, url) => update({ cover_rendition_id: id, cover_url: url })} />{draft.cover_url ? <button className="button secondary" onClick={() => update({ cover_url: "", cover_rendition_id: null })}>移除本期主图</button> : null}</> : null}
      {active === "items" ? <><nav className="issue-item-selector" aria-label="选择推荐项">{draft.items.map((item, index) => <div key={item.id || index}><button type="button" aria-current={selected === index ? "true" : undefined} onClick={() => setSelected(index)}>{index + 1}. {item.title || "未填写题名"}</button><button aria-label="向前移动推荐项" disabled={index === 0} onClick={() => moveItem(index, -1)}>↑</button><button aria-label="向后移动推荐项" disabled={index === draft.items.length - 1} onClick={() => moveItem(index, 1)}>↓</button></div>)}</nav><button className="button secondary" onClick={() => { setSelected(draft.items.length); update({ items: [...draft.items, { id: createRequestKey(), kind: "planned", title: "", authors: "", version_note: "", isbn: "", doi: "", note: "", position: draft.items.length }] }); }}>添加推荐项</button>{draft.items[selected] ? <label>展项所属分组<select data-stl-select value={draft.items[selected].section_id || ""} onChange={event => update({items:draft.items.map((row,index) => index === selected ? {...row,section_id:event.target.value} : row)})}><option value="">独立推荐 / 未分组展项</option>{draft.body_blocks.filter(row => row.id && (row.type === "heading" || row.type === "analysis" && row.style === "heading")).map(row => <option key={row.id} value={row.id}>{row.text || "未命名分组"}</option>)}</select></label> : null}{draft.items[selected] ? <ItemFields onLink={linkItem} canLink={!dirty && !busy} key={draft.items[selected].id || `new-${selected}`} item={draft.items[selected]} change={item => update({ items: draft.items.map((row, i) => i === selected ? item : row) })} remove={() => { update({ items: draft.items.filter((_, i) => i !== selected).map((item, position) => ({ ...item, position })) }); setSelected(Math.max(0, selected - 1)); }} /> : null}</> : null}
      {active === "schedule" ? <><label>开始展示的日期时间<input type="datetime-local" value={draft.display_from ? localDate(draft.display_from) : ""} onChange={event => update({ display_from: event.target.value ? new Date(event.target.value).toISOString() : null })} /></label><p>留空表示确认发布后开始展示。未发布草稿不会因到期自动公开；没有新一期时保留最近的已发布一期。</p><p>{draft.has_unpublished_changes ? "存在待发布修改" : draft.published_at ? "已有正式版本" : "尚未发布"}</p></> : null}
        </fieldset></div>
        <div className={ui.drawerEnd}>{canEdit?<button type="button" disabled={locked || !dirty} onClick={saveDraft}>保存草稿</button>:null}<button type="button" className={ui.primary} disabled={editor.composing} onClick={closeSettings}>回到正文</button></div>
      </Drawer>:null}
      {suggestions&&canEdit?<Drawer open className={ui.settings} aria-label="材料建议" onRequestClose={()=>setSuggestions(false)}>
        <IssueSuggestions issueId={issueId} version={draft.edit_version} blocks={draft.body_blocks} disabled={locked||draft.body_blocks.length>=150} request={editor.request} onClose={()=>setSuggestions(false)} onInsert={block=>{
          const body_blocks=insertRelative(draft.body_blocks,block,section?.id);
          if(body_blocks){update({body_blocks});setSuggestions(false);void focusBlock(block.id!);}
        }}/>
      </Drawer>:null}
    </>}
    <IssueCollaboration issueId={issueId} version={draft.edit_version} editing={canEdit&&dirty} request={editor.request} onHistory={()=>{if(!editor.composing)setHistory(true);}}/>
    {history?<IssueHistory issueId={issueId} initialRevision={historyRevision} request={editor.request} onClose={closeHistory} canRestore={canEdit&&!assistantPending&&!editor.disabled&&!dirty&&!conflict} onRestore={editor.restoreHistory}/>:null}
    {canPublish && user ? <ArticleCommentReview key={String(user.id)} issueId={issueId} owner={String(user.id)} /> : null}
  </div>;
}
function localDate(value: string) { const date = new Date(value); return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16); }
