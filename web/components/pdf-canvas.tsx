"use client";

import type {
  PDFDocumentProxy,
  PDFDocumentLoadingTask,
  RenderTask,
} from "pdfjs-dist/types/src/display/api";
import { useEffect, useRef, useState } from "react";
import { displayedHighlightBox, displayedReaderBox, type ReaderGeometryBox } from "@/lib/reader-coordinates";

const pdfWorkerUrl = "/pdfjs/pdf.worker.min.js";

function pdfFailure(error: unknown, fallback: string) {
  if (!(error instanceof Error)) return fallback;
  if (/PDF file is empty/i.test(error.message)) return "这份 PDF 是空文件。请核对上传的版本。";
  switch (error.name) {
    case "PasswordException": return "这份 PDF 需要密码。请单独打开文件。";
    case "InvalidPDFException": return "文件格式有误，可能已损坏。请核对原文件。";
    case "MissingPDFException": return "未找到这份 PDF。请从书目页重新打开。";
    default: return /[一-鿿]/u.test(error.message) ? error.message : fallback;
  }
}

export type CanonicalBlock = ReaderGeometryBox & {
  id: string;
  order: number;
  type: string;
  text: string;
  bbox: number[];
  confidence: number;
};

export type PageHighlight = ReaderGeometryBox & {
  bbox: number[];
  annotationId?: string;
  kind?: "search" | "highlight" | "underline" | "note";
  source?: "pdf-text" | "ocr-estimate";
};

type PageDimensions = {
  width: number;
  height: number;
};

type AvailableSize = {
  width: number;
  height: number;
};

export function PdfCanvas({
  url,
  page,
  zoom,
  sourceWidth,
  sourceHeight,
  canonicalBlocks,
  highlights,
  onDocumentLoad,
  navigationTarget,
  withCredentials = false,
  editorOwner,
}: {
  url: string;
  page: number;
  zoom: number;
  sourceWidth: number;
  sourceHeight: number;
  canonicalBlocks: CanonicalBlock[];
  highlights: PageHighlight[];
  onDocumentLoad: (pages: number) => void;
  navigationTarget?: [number, number];
  withCredentials?: boolean;
  editorOwner?: string;
}) {
  const stageRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [document, setDocument] = useState<PDFDocumentProxy | null>(null);
  const [dimensions, setDimensions] = useState<PageDimensions>({ width: 0, height: 0 });
  const [availableSize, setAvailableSize] = useState<AvailableSize>({ width: 0, height: 0 });
  const [status, setStatus] = useState("正在载入 PDF……");
  const [failure, setFailure] = useState("");

  useEffect(() => {
    const container = stageRef.current?.parentElement;
    if (!container) return;
    let frame = 0;
    const updateSize = () => {
      const style = window.getComputedStyle(container);
      const contentWidth = (
        container.clientWidth
        - Number.parseFloat(style.paddingLeft || "0")
        - Number.parseFloat(style.paddingRight || "0")
      );
      const contentHeight = (
        container.clientHeight
        - Number.parseFloat(style.paddingTop || "0")
        - Number.parseFloat(style.paddingBottom || "0")
      );
      setAvailableSize({
        width: Math.max(Math.floor(contentWidth), 0),
        height: Math.max(Math.floor(contentHeight), 0),
      });
    };
    frame = window.requestAnimationFrame(updateSize);
    const observer = new ResizeObserver(updateSize);
    observer.observe(container);
    return () => {
      window.cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let loadingTask: PDFDocumentLoadingTask | null = null;
    let loadedDocument: PDFDocumentProxy | null = null;

    async function load() {
      setFailure("");
      setStatus("正在载入 PDF……");
      const pdfjs = await import("pdfjs-dist");
      if (cancelled) return;
      pdfjs.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;
      loadingTask = pdfjs.getDocument({
        url,
        withCredentials,
        httpHeaders: editorOwner ? { "X-Editor-Owner": editorOwner } : undefined,
        rangeChunkSize: 256 * 1024,
        disableStream: true,
        disableAutoFetch: true,
        enableXfa: true,
        cMapUrl: "/pdfjs/cmaps/",
        cMapPacked: true,
        standardFontDataUrl: "/pdfjs/standard_fonts/",
        wasmUrl: "/pdfjs/wasm/",
      });
      loadedDocument = await loadingTask.promise;
      if (cancelled) return;
      setDocument(loadedDocument);
      onDocumentLoad(loadedDocument.numPages);
    }

    load().catch((error: unknown) => {
      if (cancelled) return;
      setDocument(null);
      setFailure(pdfFailure(error, "未能载入 PDF。请重试或单独打开文件。"));
      setStatus("");
    });

    return () => {
      cancelled = true;
      setDocument(null);
      void loadingTask?.destroy();
      if (loadedDocument && !loadingTask) {
        void loadedDocument.destroy();
      }
    };
  }, [onDocumentLoad, url, withCredentials, editorOwner]);

  useEffect(() => {
    if (!document || !canvasRef.current) return;
    const pdfDocument = document;
    let cancelled = false;
    let renderTask: RenderTask | null = null;

    async function render() {
      const pdfPage = await pdfDocument.getPage(
        Math.min(Math.max(page, 1), pdfDocument.numPages),
      );
      if (cancelled || !canvasRef.current) return;
      const naturalViewport = pdfPage.getViewport({ scale: 1 });
      const fitScale = Math.min(
        1.15,
        availableSize.width
          ? availableSize.width / naturalViewport.width
          : 1.15,
        availableSize.height
          ? availableSize.height / naturalViewport.height
          : 1.15,
      );
      const viewport = pdfPage.getViewport({
        scale: Math.max(fitScale, 0.1) * (zoom / 100),
      });
      const outputScale = Math.min(window.devicePixelRatio || 1, 2);
      const canvas = canvasRef.current;
      const context = canvas.getContext("2d", { alpha: false });
      if (!context) throw new Error("浏览器无法创建 PDF 画布。");

      canvas.width = Math.floor(viewport.width * outputScale);
      canvas.height = Math.floor(viewport.height * outputScale);
      canvas.style.width = `${viewport.width}px`;
      canvas.style.height = `${viewport.height}px`;
      setDimensions({ width: viewport.width, height: viewport.height });

      renderTask = pdfPage.render({
        canvas,
        canvasContext: context,
        viewport,
        transform: outputScale === 1 ? undefined : [outputScale, 0, 0, outputScale, 0, 0],
      });
      await renderTask.promise;
      if (!cancelled) setStatus("");
    }

    setStatus(`正在渲染第 ${page} 页……`);
    setFailure("");
    render().catch((error: unknown) => {
      if (cancelled || error instanceof Error && error.name === "RenderingCancelledException") return;
      setFailure(pdfFailure(error, "请重新加载，或单独打开 PDF 查看这一页。"));
      setStatus("");
    });

    return () => {
      cancelled = true;
      renderTask?.cancel();
    };
  }, [availableSize, document, page, zoom]);

  return (
    <div
      className={`pdf-canvas-stage ${status ? "is-rendering" : "is-ready"}`}
      ref={stageRef}
      style={{ width: dimensions.width || undefined, minHeight: dimensions.height || 720 }}
      aria-busy={Boolean(status)}
    >
      <canvas ref={canvasRef} aria-label={`PDF 第 ${page} 页`} />
      {dimensions.width ? (
        <div className="canonical-text-layer" aria-label="可选择的规范文字层">
          {canonicalBlocks.map((block) => {
            const box = displayedReaderBox(block, dimensions.width, dimensions.height);
            if (!box) return null;
            const [x0, y0, x1, y1] = box;
            return (
              <span
                data-block-id={block.id}
                data-confidence={block.confidence}
                key={block.id}
                style={{
                  left: x0,
                  top: y0,
                  width: Math.max(x1 - x0, 1),
                  height: Math.max(y1 - y0, 1),
                  fontSize: Math.max(Math.min((y1 - y0) * 0.36, 18), 6),
                }}
              >
                {block.text}
              </span>
            );
          })}
        </div>
      ) : null}
      <div className="pdf-search-highlights" aria-hidden>
        {highlights.map((highlight, index) => {
          const box = displayedHighlightBox(highlight, dimensions.width, dimensions.height, sourceWidth, sourceHeight);
          if (!box) return null;
          const [x0, y0, x1, y1] = box;
          return (
            <i
              className={highlight.kind ?? "search"}
              data-source={highlight.source}
              data-reader-annotation-id={highlight.annotationId}
              key={`${x0}-${y0}-${index}`}
              style={{
                left: x0,
                top: y0,
                width: Math.max(x1 - x0, 3),
                height: Math.max(y1 - y0, 3),
              }}
            />
          );
        })}
      </div>
      {navigationTarget?.length === 2 && navigationTarget.every(value => Number.isFinite(value) && value >= 0 && value <= 1) && dimensions.width ?
        <span className="pdf-navigation-target" role="img" aria-label="目录跳转落点" style={{ position: "absolute", left: -12, top: `${navigationTarget[1] * 100}%`, pointerEvents: "none" }} /> : null}
      {status ? <p className="pdf-render-status">{status}</p> : null}
      {failure ? (
        <div className="pdf-render-error" role="alert">
          <strong>这一页暂时无法显示</strong>
          <span>{failure}</span>
          <a href={url}>直接打开 PDF</a>
        </div>
      ) : null}
    </div>
  );
}
