import { useState } from "react";
import { Monitor, Smartphone, Pencil } from "lucide-react";
import { EditorialImage } from "@/components/public/editorial-directory";
import { IssueBlockView } from "@/components/public/issue-block-view";
import { isIssueCredit, IssueIntroduction } from "@/components/public/issue-reading";
import type { RecommendationIssue } from "@/lib/api/recommendation-issues.types";
import reading from "@/components/public/editorial.module.css";
import ui from "./issue-desk.module.css";

export function IssueProof({ issue, onEdit }: { issue: RecommendationIssue; onEdit: (id: string) => void }) {
  const [phone,setPhone]=useState(false);
  return <section className={ui.proof} aria-label="文章预览">
    <div className={ui.previewSize}>
      <span>当前稿件</span>
      <button type="button" aria-pressed={!phone} onClick={()=>setPhone(false)}><Monitor size={15}/>桌面</button>
      <button type="button" aria-pressed={phone} onClick={()=>setPhone(true)}><Smartphone size={15}/>手机</button>
    </div>
    <article className={reading.prose+" "+ui.proofPage} data-phone={phone}>
      <h1>{issue.title||"文章标题待填写"}</h1>
      <div className={ui.byline}>{[issue.public_byline,issue.issue_label].filter(Boolean).join("　")}</div>
      {issue.introduction?<IssueIntroduction className={ui.dek} text={issue.introduction} />:null}
      {issue.cover_url?<EditorialImage src={issue.cover_url}/>:null}
      {issue.body_blocks.map((block,index)=>{
        const id=block.id || String(index);
        return <section className={ui.proofBlock} id={"proof-block-"+id} key={id}>
          <button type="button" className={ui.backToBlock} aria-label={"编辑第 "+(index+1)+" 块"} onClick={()=>onEdit(id)}><Pencil size={13}/></button>
          <IssueBlockView block={block} credit={isIssueCredit(issue.body_blocks,index)}/>
        </section>;
      })}
      {issue.items.length?<section><h3>相关材料</h3>{issue.items.map((item,index)=><div key={item.id||index}><h4>{item.title||"题名待填写"}</h4><p>{item.authors}</p><p>{item.note}</p></div>)}</section>:null}
    </article>
  </section>;
}
