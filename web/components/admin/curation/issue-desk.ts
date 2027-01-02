import type { IssueBlock } from "@/lib/api/recommendation-issues.types";
import { bookReference, readerPage } from "@/lib/book-reference";

export function insertRelative(blocks: IssueBlock[], block: IssueBlock, after?: string) {
  if (blocks.length >= 150) return null;
  const at = after ? blocks.findIndex((row,index) => (row.id || String(index)) === after) + 1 : blocks.length;
  if (after && !at) return null;
  return [...blocks.slice(0, at), block, ...blocks.slice(at)];
}

export function sectionHeading(block: IssueBlock) {
  return block.type === "heading" || block.type === "analysis" && block.style === "heading";
}

export function excerptLocations(block: IssueBlock) {
  if (block.source_status === "unavailable") return [];
  if (block.type === "quote") {
    const link = block.text_marks?.find(mark => mark.kind === "link" && !mark.start && mark.end === block.text.length);
    const target = readerPage(link?.href);
    const note = target && bookReference(target);
    return note?.verified ? [note] : [];
  }
  return (block.resolved_sources ?? []).filter(s => s.type === "span").map(bookReference);
}

export function excerptNotes(block: IssueBlock) {
  if (block.source_status === "unavailable") return ["来源待核对"];
  const locations = excerptLocations(block);
  if (!locations.length && block.type === "quote") return [block.source || "未填写出处"];
  return [...new Set(locations.map(({book, chapter, page}) => [book, chapter, page].filter(Boolean).join("　")))];
}

export function issueSections(blocks: IssueBlock[]) {
  const sections: Array<{start:number; end:number; title:string; heading:boolean}> = [];
  for (const [index,block] of blocks.entries()) {
    const heading = sectionHeading(block) && (block.heading_level || 1) === 1;
    if (index===0 || heading) {
      sections.push({start:index, end:index, heading, title:heading ? block.text.trim() || "未题名章节" : "正文"});
    }
    sections[sections.length-1].end=index;
  }
  return sections;
}

export function materialFamily(block: IssueBlock) {
  if (block.source_status==="unavailable") return "missing";
  if (sectionHeading(block)) return "section";
  if (block.type==="quote" || block.type==="evidence") return "source";
  if (block.type==="comparison" || block.type==="image") return "figure";
  if (block.type==="paragraph" || block.type==="link") return "text";
  return "related";
}

// Reorder using stable ids so a stale drag can never move another passage.
export function placeAfter(blocks: IssueBlock[], id: string, anchor: string) {
  if (!id || id===anchor) return null;
  const at=blocks.findIndex(block=>block.id===id);
  if (at<0 || sectionHeading(blocks[at])) return null;
  const rest=blocks.filter((_,index)=>index!==at);
  const position=anchor ? rest.findIndex(block=>block.id===anchor)+1 : 0;
  if ((anchor && !position) || position===at) return null;
  return [...rest.slice(0,position),blocks[at],...rest.slice(position)];
}
