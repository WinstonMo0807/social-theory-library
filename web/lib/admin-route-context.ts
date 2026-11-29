export type AdminSearchParams = Record<string, string | string[] | undefined>;

export function firstParam(value: string | string[] | undefined, fallback = "") {
  return (Array.isArray(value) ? value[0] : value) ?? fallback;
}

/** Return destinations are same-origin admin paths, never caller-provided origins. */
export function safeAdminHref(value: string | null | undefined, fallback = "/admin/library") {
  if (!value || !/^\/admin(?:\/|\?|#|$)/.test(value) || /[\\\u0000-\u001f\u007f]/.test(value)) return fallback;
  const parsed = new URL(value, "https://admin.invalid");
  if (parsed.origin !== "https://admin.invalid" || !/^\/admin(?:\/|$)/.test(parsed.pathname)) return fallback;
  return `${parsed.pathname}${parsed.search}${parsed.hash}`;
}

export function preservingAdminRedirect(path: string, params: AdminSearchParams, hash = "", omit: string[] = []) {
  const url = new URL(safeAdminHref(path), "https://admin.invalid");
  for (const [key, raw] of Object.entries(params)) {
    if (omit.includes(key) || raw === undefined) continue;
    url.searchParams.delete(key);
    for (const value of Array.isArray(raw) ? raw : [raw]) url.searchParams.append(key, value);
  }
  if (hash) url.hash = hash;
  return `${url.pathname}${url.search}${url.hash}`;
}

export function withAdminReturn(target: string, returnTo: string, hash?: string) {
  const url = new URL(safeAdminHref(target), "https://admin.invalid");
  url.searchParams.set("return_to", safeAdminHref(returnTo));
  if (hash) url.hash = hash;
  return `${url.pathname}${url.search}${url.hash}`;
}

export function adminPageNumber(value: string | null | undefined) {
  const number = Number(value);
  return Number.isSafeInteger(number) && number > 0 ? number : 1;
}

/** Preserve all object/filter fields while changing only explicitly supplied keys. */
export function adminListHref(path: string, search: string, updates: Record<string, string | number | null>, clearSelection = false) {
  const params = new URLSearchParams(search);
  for (const [key, value] of Object.entries(updates)) {
    if (value === null || value === "") params.delete(key); else params.set(key, String(value));
  }
  if (clearSelection) params.delete("selection");
  return `${path}${params.size ? `?${params}` : ""}`;
}

export function adminLoginHref(pathname: string, search: string, hash = "") {
  const next = safeAdminHref(`${pathname}${search ? `?${search.replace(/^\?/, "")}` : ""}${hash}`);
  return `/login?next=${encodeURIComponent(next)}`;
}

export function adminTaskScope(pathname: string) {
  if (/^\/admin\/visual-review(?:\/|$)/.test(pathname)) return { title: "预览与批注", detail: "直接在预览页标出需要修改的地方。" };
  if (/^\/admin\/welcome(?:\/|$)/.test(pathname)) return { title: "欢迎页", detail: "先存草稿，预览后再发布欢迎页。" };
  if (/^\/admin\/support\/feedback(?:\/|$)/.test(pathname)) return { title: "反馈处理", detail: "在这里记录处理进展。需要回复读者时，请另行发邮件。" };
  if (/^\/admin\/(uploads|review|publication|cataloging|intake)(?:\/|$)/.test(pathname) || pathname === "/admin") return { title: "待办与上架", detail: "打开收件后，先核对作品与版本，再检查哪些内容可以上架。" };
  if (/^\/admin\/(library|media)(?:\/|$)/.test(pathname)) return { title: "馆藏", detail: "按版本查找文件、核对原件和查看阅读设置。上传图片后可选择展示位置。" };
  if (/^\/admin\/(reading-paths|recommendations|about)(?:\/|$)/.test(pathname)) return { title: pathname.startsWith("/admin/about") ? "网站与关于书库" : "推荐与策展", detail: "编辑推荐和页面内容，预览满意后再发布。" };
  if (/^\/admin\/(processing|status|system-health|query-lexicon|semantic-index)(?:\/|$)/.test(pathname)) return { title: "处理与服务", detail: "打开任务可查看最近一次处理时间、失败原因和重试结果。" };
  if (/^\/admin\/(settings|distribution|storage|backups|users|analytics)(?:\/|$)/.test(pathname)) return { title: "系统管理", detail: "在这里管理账号、备份和审计记录。部分操作仅限站点所有者。" };
  return { title: "知识与关联", detail: "核对原文署名和条目关系，存为草稿后可继续编辑。" };
}
