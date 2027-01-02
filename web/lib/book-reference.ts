import checkedLocations from "./reviewed-book-pages.json";

export type BookSource = {
  title?: string | null;
  work_title?: string | null;
  authors?: unknown;
  author?: string | null;
  asset_id?: string | null;
  document_revision_id?: string | null;
  reader_url?: string | null;
  reader_href?: string | null;
  page_start?: number | null;
  page_number?: number | null;
  pdf_page?: number | null;
  page_end?: number | null;
  label_source?: string | null;
  is_label_manual?: boolean;
  printed_label?: string | null;
  printed_page_label?: string | null;
  printed_page?: string | null;
  section?: string | null;
  chapter_title?: string | null;
  section_title?: string | null;
  source_outline_path?: unknown;
  section_title_status?: string;
};

type CheckedPage = { chapter: string; chapter_title: string; printed: string; part?: string };
type Interval = { first: number; last: number };
type CheckedEdition = {
  asset_id: string; author: string; title: string; pages: Record<string, CheckedPage>;
  ranges?: (Interval & { printedStart: number })[];
  chapters?: (Interval & Omit<CheckedPage, "printed">)[];
  digitalOnly?: boolean;
  romanFrontMatter?: boolean;
};
const reviewed: Record<string, CheckedEdition> = checkedLocations;

export function readerPage(href?: string | null) {
  if (!href?.startsWith("/reader/") || /[\\\s]/.test(href)) return;
  const url = new URL(href, "https://library.invalid");
  const asset = /^\/reader\/([\w-]+)\/?$/.exec(url.pathname)?.[1];
  const page = Number(url.searchParams.get("page"));
  const revision = url.searchParams.get("revision");
  if (asset && Number.isSafeInteger(page) && page > 0) {
    return { asset_id: asset, document_revision_id: revision, page_start: page };
  }
}

function authorLine(authors: unknown) {
  if (typeof authors === "string") return authors.trim();
  if (!Array.isArray(authors)) return "";
  return authors.map(a => typeof a === "string" ? a : a?.name || a?.preferred_name)
    .filter(a => typeof a === "string" && a.trim()).join("、");
}

function chapterLine(number: string, title = "", part = "") {
  const label = title.trim().replace(/^〈(.+)〉$/, "$1");
  return { ordinal: (part ? part + " " : "") + number, heading: label ? "〈" + label + "〉" : "" };
}

function usableHeading(value: unknown) {
  if (typeof value !== "string") return "";
  const title = value.trim().replace(/\s+/gu, " ");
  if (/\uFFFD|\.(?:pdg|jpe?g|tiff?|png|pdf)$|^(?:第\s*)?[０-９\d]+\s*页?$/iu.test(title)) return "";
  if (/^第\s*[〇零一二三四五六七八九十百千两０-９\d]+\s*章\s*(?:分析|讨论|论述|介绍|阐述|说明|探讨)了/u.test(title)) return "";
  return title;
}

function sourceChapter(source: BookSource) {
  const trusted = !source.section_title_status || source.section_title_status === "mapped";
  const path = trusted && Array.isArray(source.source_outline_path) ? source.source_outline_path : [];
  let ordinalOnly;
  for (const candidate of [source.chapter_title, source.section, ...path, trusted && source.section_title]) {
    const title = usableHeading(candidate);
    const match = /^(第[〇零一二三四五六七八九十百千两０-９\d]+(?:部分|编|篇)\s*)?(第\s*[〇零一二三四五六七八九十百千两０-９\d]+\s*章|导论|绪论|序章|结语|附录)[\s、.:：]*(.*)$/u.exec(title);
    if (!match) continue;
    const current = chapterLine(match[2].replace(/\s/g, ""), usableHeading(match[3]), match[1]?.trim());
    if (ordinalOnly && current.ordinal !== ordinalOnly.ordinal) continue;
    if (current.heading) return current;
    ordinalOnly = current;
  }
  const heading = usableHeading(source.chapter_title) || (source.section_title_status === "mapped" ? usableHeading(source.section_title) : "");
  return ordinalOnly || { ordinal: "", heading };
}

function printPage(raw?: string | null) {
  const label = String(raw ?? "").trim().replace(/^第\s*/, "").replace(/\s*页$/, "")
    .replace(/[０-９]/gu, n => String(n.charCodeAt(0) - 0xff10));
  if (/^\d{1,6}$/.test(label)) return Number(label) > 0 ? String(Number(label)) : "";
  const pair = /^(\d{1,6})\s*([-–至])\s*(\d{1,6})$/u.exec(label);
  if (pair) return +pair[1] > 0 && +pair[3] > +pair[1] ? +pair[1] + pair[2] + +pair[3] : "";
  if (/^[一二三四五六七八九十百千〇零]+$/u.test(label) && /[一二三四五六七八九十百千]/u.test(label)) return label;
  return label && /^M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$/i.test(label.normalize("NFKC")) ? label : "";
}

// Match only checked, inclusive intervals for this precise file and revision.
// The display folio is independent of the physical PDF page in the link.
export function bookReferenceParts(source: BookSource) {
  const target = readerPage(source.reader_url || source.reader_href);
  const asset = source.asset_id || target?.asset_id;
  const revision = source.document_revision_id || target?.document_revision_id;
  const start = source.page_start ?? source.pdf_page ?? source.page_number ?? target?.page_start;
  const end = source.page_end;
  const range = Boolean(start && end && end > start);
  const candidate = revision && Object.hasOwn(reviewed, revision) ? reviewed[revision] : undefined;
  const consistent = !target || (target.asset_id === asset && target.page_start === start &&
    (!target.document_revision_id || target.document_revision_id === revision));
  const edition = candidate && consistent && asset === candidate.asset_id && start && Number.isSafeInteger(start) && !range ? candidate : undefined;
  const contains = (r: Interval) => !!start && r.first <= start && start <= r.last;
  const entry = start ? edition?.pages[start] : undefined;
  const interval = edition?.ranges?.find(contains);
  const location = entry || edition?.chapters?.find(contains);
  const checked = location && (entry || interval || edition?.digitalOnly);
  const author = (checked && edition?.author) || authorLine(source.authors) || source.author || "";
  const title = ((checked && edition?.title) || source.work_title || source.title || "").trim();
  const bookTitle = title && !title.startsWith("《") ? "《" + title + "》" : title;
  const chapter = location ? chapterLine(location.chapter, location.chapter_title, location.part) :
    edition?.chapters ? {ordinal: "", heading: ""} : sourceChapter(source);
  const fileIndex = !source.is_label_manual && (source.label_source === "file_index" || source.label_source === "sequence");
  const fallback = fileIndex ? "" : [source.printed_label, source.printed_page_label, source.printed_page]
    .map(printPage).find(p => p && (!range || /[-–至]/.test(p)));
  // Technical end sheets and blank leaves sometimes still have a numeric PDF label.
  const outside = edition?.digitalOnly || (edition?.ranges && !source.is_label_manual &&
    !(edition.romanFrontMatter && start && start < edition.ranges[0].first && /^[ivxlcdm]+$/i.test(fallback || "")));
  const printed = entry ? entry.printed : interval && start ? String(interval.printedStart + start - interval.first) :
    (outside ? "" : fallback);
  const print = Boolean(printed);
  const digital = !print && start && start > 0;
  const pageNumber = printed || (digital ? String(start) + (range ? "至" + end : "") : "");
  const pageSource = digital ? (checked ? "电子版" : "PDF ") : "";
  return { author, bookTitle, ...chapter, pageNumber, pageSource, verified: Boolean(checked) };
}

// Keep the compact text stable for lookup, copying and matching comparison sources.
export function bookReference(source: BookSource) {
  const {author, bookTitle, ordinal, heading, pageSource, pageNumber, verified} = bookReferenceParts(source);
  const page = pageNumber ? pageSource + "第" + pageNumber + "页" : "";
  return { book: author + bookTitle, chapter: ordinal + heading, page, verified };
}
