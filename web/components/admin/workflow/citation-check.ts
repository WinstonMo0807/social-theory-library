import type {IssueBlock, IssueResolvedSource, IssueSourceReference} from "@/lib/api/recommendation-issues.types";

export type Request = {title:string; quote:string};
export type Finding = Request & {block:number; caution:"indirect"|"unclear"|"incomplete"|""};
export type Located = {state:"found"; target:IssueSourceReference; source:IssueResolvedSource & {
  before:string; after:string; text:string; reader_url:string; page_start:number
}};
export type Match = Located | {state:"missing"|"editions"|"title_only"|"fragment"|"repeated"|"unlocated"};
export type Check = {results:Match[]; fingerprint:string};
export type Inspect = (inputs:Request[],signal:AbortSignal,fingerprint?:string)=>Promise<Check>;

// Only a single explicit title and quote in the same sentence can be paired.
// Never infer a speaker from a book title or send a whole block to the server.
export function citations(blocks:IssueBlock[]) {
  const items:Finding[]=[];
  blocks.forEach((row,block)=>{
    if (!["paragraph","analysis","quote"].includes(row.type)||row.style==="heading") return;
    const unmatched=/[《》“”「」]/u.test(row.text.replace(/“[^“”\n]+”|「[^「」\n]+」|《[^《》\n]+》/gu,""));
    for (const [line] of row.text.matchAll(/(?:“[^”\n]*”|「[^」\n]*」|《[^》\n]*》|[^。！？\n“「《])+/gu)){
      const titles=Array.from(line.matchAll(/《([^《》\n]+)》/gu),m=>m[1].trim());
      const quotes=Array.from(line.matchAll(/“([^”\n]+)”|「([^」\n]+)」/gu),m=>(m[1]||m[2]).trim());
      if (!titles.length&&!quotes.length)continue;
      const title=titles[0]||"",quote=quotes[0]||"";
      const caution = /转引|转述|引自|据引|援引|转录/u.test(line)?"indirect":
        titles.length!==1||quotes.length>1?"unclear":
        unmatched||title.length>120||quote.length>240||!title||/[「“《]/u.test(quote)?"incomplete":"";
      items.push({title,quote,block,caution});
    }
  });
  return items;
}

export function batch(items:Finding[]) {
  const queries:Request[]=[], indices=items.map(({title,quote,caution})=>{
    if(caution)return -1;
    const i=queries.findIndex(q=>q.title===title&&q.quote===quote);
    if(i!==-1)return i;
    return queries.push({title,quote})-1;
  });
  return {queries,indices};
}

export function canAttach(block:IssueBlock, match:Located) {
  return !!block.id && (block.type==="paragraph"||block.type==="analysis") &&
    block.style!=="heading" && block.source_status!=="unavailable" &&
    (block.references?.length||0)<40 && !block.references?.some(r=>r.type==="span"&&r.id===match.target.id);
}

export function withReference(block:IssueBlock, item:Finding, result:Located):IssueBlock {
  const {target,source}=result;
  if(!canAttach(block,result)||item.caution||item.quote.length<8||source.text!==item.quote||
     source.title!==item.title||!block.text.includes(item.quote)||target.type!=="span"||
     !target.id||!target.document_revision_id||target.id!==source.id||
     target.document_revision_id!==source.document_revision_id)throw new Error("请重新核对这一段。");
  return {...block,type:"analysis",style:"paragraph",references:[...(block.references||[]),target],
    resolved_sources:[...(block.resolved_sources||[]),source]};
}
