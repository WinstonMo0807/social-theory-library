"use client";


import { LoadingState } from "@/components/ui/loading-state";
import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Maximize2, Minus, Plus } from "lucide-react";
import { subscribeToSessionChanges } from "@/lib/api";
import { apiEndpoint } from "@/lib/runtime-api";
import { withPrivateOwner } from "@/lib/api/private-owner";
import { PdfCanvas } from "@/components/pdf-canvas";
import type { OutlineAsset } from "@/lib/api/curation-workspace.client";
import styles from "./document-outline.module.css";

export function OutlinePdfPreview({ asset, ownerId, page, setPage, navigationTarget, onFileReady, layout, loadOnly }: {
  asset: OutlineAsset; ownerId: string; page: number; setPage: (page: number) => void; navigationTarget?: [number, number];
  onFileReady?: (url: string) => void; layout?: "ocr"; loadOnly?: boolean;
}) {
  const [file, setFile] = useState<{ key: string; url: string } | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [zoom, setZoom] = useState(100);
  const [actualPages, setActualPages] = useState(0);
  const [pageInput, setPageInput] = useState<string | null>(null);
  const previewRef = useRef<HTMLElement>(null);
  const [displayError, setDisplayError] = useState("");
  const key = `${ownerId}:${asset.id}:${asset.sha256}`;
  const url = file?.key === key ? file.url : "";
  const total = actualPages || asset.page_count;
  const jump = (next: number) => {
    setPageInput(null);
    if (Number.isInteger(next) && next > 0 && next <= total) setPage(next);
  };
  const onLoad = useCallback((count: number) => setActualPages(count), []);
  useEffect(() => {
    const controller = new AbortController();
    const clear = () => {
      controller.abort();
      setFile(null);
      onFileReady?.("");
    };
    const unsubscribe = subscribeToSessionChanges(clear);
    const previewUrl = apiEndpoint(`/distribution/admin/assets/${encodeURIComponent(asset.id)}/preview/`);
    void withPrivateOwner(ownerId, async () => {
      const response = await fetch(previewUrl, {
        method: "HEAD", credentials: "include", cache: "no-store",
        headers: { "X-Editor-Owner": ownerId }, signal: controller.signal,
      });
      if (!response.ok) throw new Error(`阅读文件暂时无法预览（${response.status}）。`);
      return previewUrl;
    }, controller.signal).then(url => {
      if (controller.signal.aborted) return;
      setFile({ key, url });
      setError("");
      onFileReady?.(url);
    }).catch((reason: unknown) => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "阅读文件暂时无法预览。");
    });
    return () => { controller.abort(); unsubscribe(); onFileReady?.(""); };
  }, [ownerId, asset.id, asset.preview_url, key, attempt, onFileReady]);
  if(loadOnly)return error?<div className={styles.notice} role="alert"><p>{error}</p><button type="button" onClick={()=>{setError("");setAttempt(value=>value+1);}}>重新读取 PDF 缩略图</button></div>:null;
  return <section ref={previewRef} className={styles.preview} data-preview-layout={layout} aria-label="对应页面预览">
    <header><h2>{layout==="ocr"?"页面图像":"对应页面预览"}</h2><span>PDF 第 {page} 页 / 共 {total || "—"} 页</span></header>
    <div className={styles.pdfToolbar} data-pdf-toolbar>
      {layout!=="ocr"?<><button type="button" aria-label="上一页" disabled={page <= 1} onClick={() => jump(page - 1)}><ChevronLeft size={15} /></button>
      <form onSubmit={event => { event.preventDefault(); jump(Number(pageInput ?? page)); }}>
        <input aria-label="预览 PDF 页码" type="number" min={1} max={total || undefined} value={pageInput ?? page} onChange={event => setPageInput(event.target.value)} onBlur={() => jump(Number(pageInput ?? page))} /><span> / {total || "—"}</span>
      </form>
      <button type="button" aria-label="下一页" disabled={!total || page >= total} onClick={() => jump(page + 1)}><ChevronRight size={15} /></button></>:null}
      <button type="button" aria-label="缩小页面" disabled={zoom <= 60} onClick={() => setZoom(value => value - 20)}><Minus size={14} /></button>
      <button type="button" aria-label="恢复页面缩放" onClick={() => setZoom(100)}>{zoom}%</button>
      <button type="button" aria-label="放大页面" disabled={zoom >= 200} onClick={() => setZoom(value => value + 20)}><Plus size={14} /></button>
      {layout!=="ocr"?<button type="button" aria-label="全屏预览" onClick={()=>{setDisplayError("");if(!previewRef.current?.requestFullscreen){setDisplayError("当前浏览器不支持全屏，可使用上方缩放查看页面。");return;}void (document.fullscreenElement?document.exitFullscreen():previewRef.current.requestFullscreen()).catch(()=>setDisplayError("当前浏览器无法打开全屏，可使用上方缩放查看页面。"));}}><Maximize2 size={14}/></button>:null}
    </div>
    {displayError?<p className={styles.caption} role="status">{displayError}</p>:null}
    {error ? <div className={styles.notice} role="alert"><p>{error}</p><button type="button" onClick={() => { setError(""); setAttempt(value => value + 1); }}>重新读取 PDF</button></div> : !url ? <LoadingState role="status" className={styles.notice}>正在读取当前文件……</LoadingState> :
      page > total && total > 0 ? <p role="alert" className={styles.notice}>所选页超出实际 PDF 页数，请校准节点。</p> :
        <div className={styles.canvas} data-pdf-canvas data-navigation={Boolean(navigationTarget)}><PdfCanvas key={url} url={url} withCredentials editorOwner={ownerId} page={page} zoom={zoom} sourceWidth={0} sourceHeight={0} canonicalBlocks={[]} highlights={[]} onDocumentLoad={onLoad} navigationTarget={navigationTarget} /></div>}
    {navigationTarget?<p className={styles.caption}>左侧金色标记对应跳转高度。</p>:null}
  </section>;
}
