"use client";


import { LoadingState } from "@/components/ui/loading-state";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { BookOpen, ChevronDown, Eye, FileText, LayoutGrid, List, Pencil, Plus, Search } from "lucide-react";
import { apiRequest, getServerSessionCredential, subscribeToSessionChanges } from "@/lib/api";
import { hasAdminCapability, useAdminSession } from "@/lib/admin-session";
import { adminListHref, withAdminReturn } from "@/lib/admin-route-context";
import { usePersistentWorkspace } from "@/lib/api/use-persistent-workspace";
import { useUnsavedForm } from "@/lib/use-unsaved-form";
import type { IssuePage } from "@/lib/api/recommendation-issues.types";
import type { components } from "@/lib/api/generated/schema";
import { RecommendationsAdmin } from "@/components/knowledge-admin";
import { Dialog } from "@/components/ui/dialog";
import { RecycleControl } from "./recycle-control";
import { PrivateMediaImage } from "./media/media-crop";
import { useCatalogCommand } from "./workflow/use-intake-command";
import styles from "./article-directory.module.css";

const scopes = [["all", "全部文章"], ["unassigned", "未归组"], ["mine", "我创建的"], ["draft", "待发布修改"], ["published", "已公开"], ["scheduled", "已排期"]];
const kinds = { article: "策划文章", research: "研究论文", exhibition: "原文展览" };
const date = (value?: string | null) => value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "尚未安排";
const createPath = "/catalog/admin/recommendation-issues/create/";
type ProposalPreview = components["schemas"]["IssueProposalPreview"];
type Creation = { title: string; kind: keyof typeof kinds; proposal?: { id: string; expected_revision: number; preview_hash: string } };
type Receipt = { owner_id: string; request_id: string; state: "applied" | "cancelled"; next_url: string; issue_id: string | null; available: boolean };
type Directory = IssuePage & { page: number; pages: number };

export function IssueLayoutSwitch({gallery}:{gallery:boolean}) {
  const pathname = usePathname(), params = useSearchParams(), router = useRouter();
  function choose(next:"gallery"|"list") {
    if ((next==="gallery") !== gallery) {
      router.replace(adminListHref(pathname,params.toString(),{layout:next}),{scroll:false});
    }
  }
  return <div className={styles.layoutPicker} role="group" aria-label="文章显示方式">
    <button type="button" title="封面视图" aria-label="封面视图" aria-pressed={gallery} onClick={()=>choose("gallery")}>
      <LayoutGrid size={16} aria-hidden="true"/>封面
    </button>
    <button type="button" title="列表视图" aria-label="列表视图" aria-pressed={!gallery} onClick={()=>choose("list")}>
      <List size={17} aria-hidden="true"/>列表
    </button>
  </div>;
}

export function RecommendationIssueList({ initialTab = "issues" }: { initialTab?: "issues" | "placements" }) {
  const user = useAdminSession(), [epoch, setEpoch] = useState(0), params = useSearchParams();
  useEffect(() => subscribeToSessionChanges(() => setEpoch(value => value + 1)), []);
  return user ? <ArticleDirectory key={`${user.id}:${epoch}:${initialTab}:${params.get("proposal") || ""}`} owner={String(user.id)} home={initialTab === "placements"} canEdit={hasAdminCapability(user, "can_edit_metadata")} canReview={hasAdminCapability(user, "can_review_candidate")} /> : <LoadingState variant="screen" role="status">正在核对编辑账户…</LoadingState>;
}

function ArticleDirectory({ owner, home, canEdit, canReview }: { owner: string; home: boolean; canEdit: boolean; canReview: boolean }) {
  const params = useSearchParams(), router = useRouter(), pathname = usePathname();
  const proposalId = !home ? params.get("proposal") || "" : "";
  const validProposal = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(proposalId);
  const scope = scopes.some(([key]) => key === params.get("scope")) ? params.get("scope")! : "all";
  const query = params.get("q") || "", page = params.get("page") || "1";
  const load = useCallback((url: string, signal: AbortSignal) => apiRequest<Directory>(url, { signal, cache: "no-store", headers: { "X-Editor-Owner": owner } }, getServerSessionCredential(), false), [owner]);
  const resource = usePersistentWorkspace<Directory>(home ? "" : `/catalog/admin/recommendation-issues/?${new URLSearchParams({ q: query, page, scope })}`, owner, undefined, load);
  const loadProposal = useCallback((url: string, signal: AbortSignal) => apiRequest<ProposalPreview>(url, { signal, cache: "no-store", headers: { "X-Editor-Owner": owner } }, getServerSessionCredential(), false), [owner]);
  const proposalResource = usePersistentWorkspace<ProposalPreview>(validProposal && canEdit && canReview ? `/catalog/admin/recommendation-issues/proposals/${proposalId}/` : "", owner, undefined, loadProposal);
  const proposal = proposalResource.error ? null : proposalResource.data;
  const data = resource.data, selectedId = params.get("article");
  const gallery = params.get("layout") !== "list";
  function articleHref(id: string, suffix = "") {
    const directory = adminListHref(pathname, params.toString(), { article: id, proposal: null });
    return withAdminReturn("/admin/recommendations/issues/" + id + suffix, directory);
  }
  const [open, setOpen] = useState(false), [title, setTitle] = useState(""), [kind, setKind] = useState<Creation["kind"]>("article"), [message, setMessage] = useState("");
  const [confirmedHash, setConfirmedHash] = useState("");
  const command = useCatalogCommand<Creation, Receipt>(owner, createPath, `stl-article-create:${owner}`, row => row.available ? Boolean(row.issue_id && row.next_url === `/admin/recommendations/issues/${row.issue_id}`) : row.available === false && row.issue_id === null && row.next_url === "");
  const locked = !canEdit || !command.ready || command.busy || Boolean(command.recovery);
  const proposalLocked = Boolean(proposalId && (!validProposal || !canReview || !proposal || proposal.already_created || proposal.review_state === "declined"));
  useUnsavedForm(Boolean(title.trim() || command.recovery), false);
  const change = (values: Record<string, string | number | null>) => router.push(adminListHref(pathname, params.toString(), values));
  function accept(result: Receipt | null) {
    if (!result) return;
    if (result.state === "cancelled") { setMessage("尚未执行的新建请求已停止，标题仍保留。"); return; }
    if (!result.available) { setTitle(""); setOpen(false); setMessage("原文章已创建，但目前已回收或不在当前项目可见范围。请联系项目负责人核对，勿重复创建同一文章。"); resource.reload(); return; }
    setTitle(""); setOpen(false); router.push(withAdminReturn(result.next_url, "/admin/recommendations?view=legacy"));
  }
  function close() { if (!command.busy) setOpen(false); }
  function search(event: FormEvent<HTMLFormElement>) { event.preventDefault(); change({ q: String(new FormData(event.currentTarget).get("q") || "").trim() || null, page: 1, article: null }); }
  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (locked || proposalLocked || proposalId && (!proposal || confirmedHash !== proposal.preview_hash)) return;
    void command.send({ title: title.trim(), kind, ...(proposalId && proposal ? { proposal: { id: proposalId, expected_revision: proposal.expected_revision, preview_hash: proposal.preview_hash } } : {}) }).then(accept);
  }
  return <main className={styles.page + " " + styles.workbench} data-articles={!home || undefined}>
    <nav className={styles.breadcrumb} aria-label="当前位置"><Link href="/admin/recommendations">特别策划</Link><span>› {home ? "首页推荐编排" : "文章目录"}</span></nav>
    <header className={styles.heading}><div><h1>{home ? "首页推荐编排" : "文章目录"}</h1>{home ? <p>维护首页学者、主题和阅读内容的选择与顺序。</p> : null}</div><div className={styles.actions}>{home ? <Link href="/home" target="_blank" rel="noopener noreferrer">查看当前公开首页</Link> : canEdit ? <button className={styles.primary} disabled={locked || proposalLocked} onClick={() => setOpen(true)}><Plus size={15} />{proposalId ? "按提案建立草稿" : "新建文章"}</button> : null}</div></header>
    <nav className={styles.tabs} aria-label="内容管理范围"><Link href="/admin/recommendations">策划项目</Link><Link aria-current={!home ? "page" : undefined} href="/admin/recommendations?view=legacy">文章目录</Link><Link aria-current={home ? "page" : undefined} href="/admin/recommendations?view=home">首页编排</Link></nav>
    {message || command.error ? <p className={styles.notice} role={command.error ? "alert" : "status"}>{command.error || message}</p> : null}
    {command.recovery ? <aside className={styles.notice}><p>请先查看上次新建的结果，避免重复创建。取消时如果文章已建好，仍会显示这篇文章。</p><div className={styles.actions}><button disabled={command.busy} onClick={() => void command.lookup().then(accept)}>查询原文章</button>{command.canRetry ? <button disabled={command.busy} onClick={() => void command.send().then(accept)}>按原内容重试</button> : null}<button disabled={command.busy} onClick={() => void command.lookup(true).then(accept)}>停止尚未执行的请求</button></div></aside> : null}
    {proposalId ? <section className={styles.proposal} aria-labelledby="proposal-scope-title"><div className={styles.actions}><h2 id="proposal-scope-title">策划提案接手范围</h2>{validProposal ? <Link href={`/account/sharing/${proposalId}`}>返回原提案评阅</Link> : null}<Link href="/admin/recommendations?view=legacy">退出提案接手</Link></div>
      {!validProposal ? <p role="alert">提案地址不完整，请从原分享记录重新进入。</p> : !canReview || !canEdit ? <p role="alert">接手提案需要策划审核和文章编辑权限。</p> : proposalResource.error ? <p role="alert">{proposalResource.error}<button disabled={command.busy} onClick={proposalResource.reload}>重新核对提案</button></p> : !proposal ? <LoadingState role="status">正在核对提案授权和公开版本…</LoadingState> : <>
        <p>本次所选 {proposal.selected_material_count} 项材料对应 {proposal.materials.length} 个公开版本；同版本的重复引用只列一次。草稿会加入下列书目，文章标题由编辑另行填写。</p>
        {proposal.materials.length ? <ol className={styles.proposalItems}>{proposal.materials.map(item => <li key={item.edition_id}><Link href={item.href} target="_blank" rel="noopener noreferrer">{item.title}</Link><span>{item.authors.join("、") || "署名待补"}{item.version_note ? ` · ${item.version_note}` : ""}</span></li>)}</ol> : <p>提案没有选择公开书目，可建立空白文章草稿，继续在原提案中讨论选题。</p>}
        <p className={styles.muted}>保留在原提案中，不写入文章：{proposal.excluded.join("、")}。提案撤回、到期或原内容变化后停止交付；已选入草稿的公开书目由原文章编辑和发布流程管理。</p>
        {proposal.already_created ? proposal.issue_id && proposal.next_url === `/admin/recommendations/issues/${proposal.issue_id}` ? <Link className={styles.primary} href={proposal.next_url}>继续已有文章草稿</Link> : <p role="status">此提案已经建立文章，目前已回收或不在你的项目可见范围。请联系项目负责人核对，不会重复建立。</p> : proposal.review_state === "declined" ? <p role="status">提案目前为未采用，请先返回原提案恢复策划讨论状态。</p> : <p className={styles.muted}>只建立未公开草稿。后续发布仍需完整预览与发布检查。</p>}
        <button disabled={command.busy} onClick={() => { setConfirmedHash(""); proposalResource.reload(); }}>重新核对入编范围</button>
      </>}
    </section> : null}
    {home ? <div className={styles.home}><RecommendationsAdmin embedded /></div> : <>
      <section className={styles.directory} aria-label="文章目录" data-gallery={gallery || undefined}>
        <div className={styles.tools}>
          <nav className={styles.filters} aria-label="文章范围">
            {scopes.map(([key, label]) => <button key={key} type="button" aria-pressed={scope === key}
              onClick={() => change({ scope: key, page: 1, article: null })}>{label}</button>)}
          </nav>
          <form className={styles.search} onSubmit={search}>
            <Search size={16} aria-hidden="true" />
            <input key={query} type="search" name="q" defaultValue={query} maxLength={200} placeholder="搜索文章标题" aria-label="搜索文章标题" />
            <button>查找</button>
          </form>
        </div>
        {resource.error ? <p className={styles.notice} role="alert">{resource.error}<button onClick={resource.reload}>重新读取</button></p> : null}
        {resource.loading ? <LoadingState role="status">正在读取可见文章…</LoadingState> : null}
        {data ? <>
          <div className={styles.resultCount}>
            <span role="status">{data.count} 篇文章{query ? " · “" + query + "”" : ""}</span>
            {query || scope !== "all" ? <button type="button" onClick={() => change({ scope: null, q: null, page: null, article: null })}>清除筛选</button> : null}
            {data.results.length ? <IssueLayoutSwitch gallery={gallery}/> : null}
          </div>
          {data.results.length && !gallery ? <div className={styles.columnHead} aria-hidden="true">
            <span>标题与项目</span><span>状态</span><span>最近保存</span><span>操作</span>
          </div> : null}
          <div className={styles.articles}>
          {data.results.map(row => {
            const expanded = selectedId === row.id;
            const editable = canEdit && !row.project_archived;
            const problems = row.body_source_problems || [];
            const detailsId = "article-info-" + row.id;
            const projectName = row.project_title || "未归组";
            const showProject = row.project_archived || !row.issue_label?.startsWith(projectName);
            const byline = [row.issue_label, row.public_byline,
              showProject ? projectName + (row.project_archived ? "（已归档）" : "") : ""
            ].filter(Boolean).join(" · ");
            return <article className={styles.entry} key={row.id} data-open={expanded || undefined}>
              <div className={styles.row}>
                <div className={styles.titleCell}>
                  <Link prefetch={false} href={articleHref(row.id)} className={styles.cover} aria-label={"打开"+row.title} tabIndex={-1}>{row.cover_url ? <PrivateMediaImage owner={owner} path={row.cover_url} alt="" /> : <FileText size={24} aria-hidden="true" />}</Link>
                  <div>
                    <h2><Link prefetch={false} href={articleHref(row.id)}>{row.title}</Link></h2>
                    <span className={styles.byline}>{byline}</span>
                  </div>
                </div>
                <div className={styles.state}>
                  <span className={styles.status} data-public={row.is_public}>{row.is_public ? "已公开" : row.is_public===false ? "未公开" : "公开状态待核"}</span>
                  {row.has_unpublished_changes ? <span>待发布修改</span> : null}
                  {problems.length ? <Link prefetch={false} href={articleHref(row.id, "?tab=body" + (problems[0].block_id ? "&block=" + encodeURIComponent(problems[0].block_id) : ""))}>
                    {problems.length} 处来源待核
                  </Link> : null}
                </div>
                <div className={styles.saved}>
                  {row.saved_at ? <time dateTime={row.saved_at} title={"最近保存 "+date(row.saved_at)}>{new Date(row.saved_at).toLocaleString("zh-CN",{dateStyle:"short",timeStyle:"short",hour12:false})}</time> : "尚未记录"}
                  {row.saved_by ? <span>{row.saved_by}</span> : null}
                </div>
                <div className={styles.rowActions}>
                  <Link prefetch={false} href={articleHref(row.id)}>{editable ? <><Pencil size={14} aria-hidden="true"/>编辑</> : "查看"}</Link>
                  {editable ? <Link prefetch={false} href={articleHref(row.id, "?tab=selection")}><BookOpen size={15} aria-hidden="true"/>选材</Link> : null}
                  <Link prefetch={false} href={articleHref(row.id, "/preview")}><Eye size={15} aria-hidden="true"/>预览</Link>
                  <button type="button" aria-expanded={expanded} aria-controls={expanded ? detailsId : undefined}
                    aria-label={row.title + "详情"} onClick={() => router.push(adminListHref(pathname, params.toString(), { article: expanded ? null : row.id }), { scroll: false })}>
                    详情<ChevronDown size={14} aria-hidden="true" />
                  </button>
                </div>
              </div>
              {expanded ? <section className={styles.inspector} id={detailsId} aria-label="所选文章">
                <div>
                  <h3>{kinds[row.article_metadata?.kind || "article"]}</h3>
                  <p className={styles.introduction}>{row.introduction || "尚未填写文章简介。"}</p>
                  <div className={styles.actions}>
                    <Link prefetch={false} href={articleHref(row.id)}>{editable ? "继续编辑文章" : "查看文章与历史"}</Link>
                    <Link prefetch={false} href={articleHref(row.id, "/preview")}>预览与发布检查</Link>
                    {row.draft_revision_id ? <Link prefetch={false} href={articleHref(row.id, "?history=" + encodeURIComponent(row.draft_revision_id))}>版本历史</Link> : null}
                    {row.is_public ? <Link href={`/recommendations/${row.slug}`} target="_blank" rel="noopener noreferrer">查看当前公开版</Link> : null}
                  </div>
                </div>
                <div>
                  <dl className={styles.facts}>
                    <div><dt>所属项目</dt><dd>{row.project_id ? <Link href={`/admin/recommendations?project=${row.project_id}`}>{row.project_title || "查看项目"}</Link> : "未归组，可在项目中加入已有文章"}</dd></div>
                    <div><dt>公开署名</dt><dd>{row.public_byline || "尚未署名"}</dd></div>
                    <div><dt>展示日期</dt><dd>{date(row.display_from)}</dd></div>
                    <div><dt>已保存内容</dt><dd>{row.body_blocks.length} 个正文区块 · {row.items.length} 项附录材料</dd></div>
                  </dl>
                  {row.project_archived ? <p className={styles.notice}>所属项目已归档。恢复项目后才能继续修改，公开状态单独管理。</p> : null}
                  {canEdit ? <div className={styles.recycle}><RecycleControl kind="recommendation-issue" id={row.id} name={row.title} disabled={Boolean(row.project_archived)} onDeleted={resource.reload} /></div> : null}
                </div>
              </section> : null}
            </article>;
          })}
          </div>
          {!data.count ? <p className={styles.empty}>当前范围没有文章，可调整筛选或新建文章。</p> : null}
          {data.pages > 1 ? <nav className={styles.pagination} aria-label="文章分页">
            <button disabled={data.page <= 1 || resource.loading} onClick={() => change({ page: data.page - 1, article: null })}>上一页</button>
            <span>{data.page}/{data.pages}</span>
            <button disabled={data.page >= data.pages || resource.loading} onClick={() => change({ page: data.page + 1, article: null })}>下一页</button>
          </nav> : null}
        </> : null}
      </section>
      {data ? <section data-content-section className={styles.schedule}><header data-section-heading>当前公开推荐与已确认排期</header><p>{data.current ? <Link href={`/recommendations/${data.current.slug}`}>当前公开推荐：{data.current.title}</Link> : "尚无生效的本期推荐。"}</p>{data.upcoming?.length ? <ul>{data.upcoming.map(row => <li key={row.id}><Link prefetch={false} href={articleHref(row.id)}>{row.title}</Link><span> · {date(row.display_from)}</span></li>)}</ul> : <p>暂无已确认的后续排期。</p>}<p className={styles.muted}>后续修改不会自动替换已确认的排期修订。首页学者与主题名单可从“首页编排”维护。</p></section> : null}
    </>}
    <Dialog open={open} onRequestClose={close} className={styles.dialog} aria-labelledby="article-create-title"><h2 id="article-create-title">{proposalId ? "从提案建立文章草稿" : "新建文章"}</h2><p>先建立独立草稿，之后可加入已有策划项目。</p><form onSubmit={create} onKeyDown={event => { if (event.key === "Enter" && event.nativeEvent.isComposing) event.preventDefault(); }}><label>文章标题<input autoFocus required maxLength={600} value={title} disabled={Boolean(command.recovery) || command.busy} onChange={event => setTitle(event.target.value)} /></label><label>内容类型<select data-stl-select value={kind} disabled={Boolean(command.recovery) || command.busy} onChange={event => setKind(event.target.value as Creation["kind"])}>{Object.entries(kinds).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>{proposalId ? <><p>只加入本次核对的 {proposal?.materials.length ?? 0} 个公开书目版本。私人问题、笔记、材料摘录和附言留在原提案中评阅。</p><label className={styles.proposalConfirm}><input type="checkbox" disabled={locked || proposalLocked} checked={Boolean(proposal && confirmedHash === proposal.preview_hash)} onChange={event => setConfirmedHash(event.target.checked && proposal ? proposal.preview_hash : "")} />我已核对入编范围，建立未公开草稿</label>{proposalLocked ? <p role="alert">提案范围或状态已变化，请返回页面重新核对。</p> : null}</> : null}{command.error ? <p role="alert">{command.error}</p> : null}{command.recovery ? <p>请关闭弹窗，回到原页查看上次操作的结果。</p> : null}<div className={styles.actions}><button type="button" disabled={command.busy} onClick={close}>返回并保留填写</button><button className={styles.primary} disabled={locked || proposalLocked || !title.trim() || Boolean(proposalId && confirmedHash !== proposal?.preview_hash)}>{command.busy ? "正在建立…" : "建立草稿并编辑"}</button></div></form></Dialog>
  </main>;
}
