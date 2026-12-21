import assert from "node:assert/strict";
import test from "node:test";
import {serve,parseRange} from "./library.mjs";
import assistant,{MODEL,answerInput} from "./intelligent.mjs";

const path="https://books.winstonmo.com/api/distribution/assets/edge-v1/12345678-1234-1234-1234-123456789012/file/";
const sha="8".repeat(64);
const req=(range,extra={},country="HK")=>Object.assign(new Request(path,
  {headers:{cookie:"fixture",...(range?{range}:{}),...extra}}), {cf:{country}});
test("mainland and unknown locations keep the authenticated origin", async()=>{
  for(const country of ["CN","T1",null,"XX",""]){
    let calls=0;
    const res=await serve(req("bytes=0-1",{"x-stl-edge":"probe-v1"},country),{},async clean=>{
      assert.equal(clean.headers.has("x-stl-edge"),false);
      calls++;
      return new Response("ok",{status:206});
    });
    assert.equal(calls,1);
    assert.equal(await res.text(),"ok");
  }
});
const check=()=>new Response(null,{headers:{"x-stl-ready":sha,etag:'"'+sha+'"',"x-stl-size":"100","content-disposition":"inline"}});
test("single or suffix range, content identity and original session",async()=>{
  assert.deepEqual(parseRange("bytes=-12",100),{offset:88,length:12});
  assert.deepEqual(parseRange("bytes=1-111",100),{offset:1,length:99});
  for(const item of ["bytes=-0","bytes=100-","bytes=0-1,2-5","bytes=-","units=47","bytes=4-1"])
    assert.equal(parseRange(item,100),null);
  for (const value of ["bytes=-12",null]){
    const r=await serve(req(value),{PRIVATE:{async get(k,{range}){
      assert.equal(k,"reading-v1/"+sha+".pdf");
      return {range,size:100,body:new Uint8Array(range?.length??100),customMetadata:{sha256:sha}};
    }}},async request=>{
      assert.equal(request.headers.get("cookie"),"fixture");
      assert.equal(request.headers.get("x-stl-edge"),"probe-v1");
      return check();
    });
    assert.equal(r.status,value?206:200);
    assert.equal(r.headers.has("x-stl-ready"),false);
    assert.equal(r.headers.get("content-range"),value?"bytes 88-99/100":null);
    assert.equal((await r.arrayBuffer()).byteLength,value?12:100);
    assert.match(r.headers.get("cache-control"),/no-store/);
  }
});
test("auth denial, withdrawal and malformed range never read the bucket",async()=>{
  let called=0;
  for (const status of [401,403,404,416,503]){
    const r=await serve(req("bytes=0-9",{"x-stl-ready":sha}),{PRIVATE:{get(){called++}}},
      async()=>new Response(null,{status}));
    assert.equal(r.status,status);
  }
  assert.equal(called,0);
});
test("storage miss, mismatched metadata, timeout all reauthorize",async()=>{
  for(const obj of [null,{size:99},{size:100,customMetadata:{sha256:"other"}},new Error("timeout")]){
    let calls=0;
    const r=await serve(req("bytes=2-5"),{PRIVATE:{get(){if(obj instanceof Error)throw obj;return obj;}}},
      async request=>{
        calls++;
        if(calls===1)return check();
        assert.equal(request.headers.has("x-stl-edge"),false);
        return new Response(null,{status:403});
      });
    assert.equal(calls,2);assert.equal(r.status,403);
  }
});
test("only anonymous navigation receives public outage content",async()=>{
  for (const header of [{},{cookie:"fixture"},{rsc:"1"},{authorization:"test"}]){
    const r=await serve(Object.assign(new Request("https://books.winstonmo.com/",{headers:{accept:"text/html",...header}}),{cf:{country:"HK"}}),
      {ASSETS:{fetch:()=>new Response("fallback")}},()=>new Response("original",{status:503}));
    assert.equal(await r.text(),Object.keys(header).length?"original":"fallback");
  }
});
test("STL Intelligent requires fresh authentication and limits the model",async()=>{
  const key="fake-fixture-secret";
  const env={SIGNING_KEY:key,AI:{run(model,data){
    assert.equal(model,MODEL);assert.equal(data.max_tokens,256);assert.equal(data.messages.length,2);
    return {response:'{"title":[1,"示例书目"]}'};
  }}};
  const body='["示例书目"]';
  const enc=new TextEncoder();
  const cryptoKey=await crypto.subtle.importKey("raw",enc.encode(key),{name:"HMAC",hash:"SHA-256"},false,["sign"]);
  async function request(age,bad=false){
    const t=String(Math.floor(Date.now()/1000)-age);
    const sig=await crypto.subtle.sign("HMAC",cryptoKey,enc.encode(t+"."+body));
    return assistant.fetch(new Request("https://example.invalid/v1/intake",{method:"POST",body,
      headers:{"X-STL-Time":t,"X-STL-Signature":bad?"0".repeat(64):Buffer.from(sig).toString("hex"),
        "Content-Length":String(enc.encode(body).length)}}),env);
  }
  assert.equal((await request(50)).status,403);
  assert.equal((await request(1,true)).status,403);
  assert.equal((await request(0)).status,200);
});

test("signed review tasks use a fixed model, bounded output and a closed task list", async()=>{
  const enc=new TextEncoder(),secret="x".repeat(40);
  const key=await crypto.subtle.importKey("raw",enc.encode(secret),{name:"HMAC",hash:"SHA-256"},false,["sign"]);
  let calls=0;
  async function invoke(data){
    const body=JSON.stringify(data),stamp=String(Math.floor(Date.now()/1000));
    const signature=await crypto.subtle.sign("HMAC",key,enc.encode(stamp+"."+body));
    return assistant.fetch(new Request("https://example.invalid/v1/intake",{method:"POST",body,
      headers:{"X-STL-Time":stamp,"X-STL-Signature":Buffer.from(signature).toString("hex"),
        "Content-Length":String(enc.encode(body).length)}}),{SIGNING_KEY:secret,AI:{async run(name,options){
      calls++;assert.equal(name,MODEL);assert.equal(options.max_tokens,256);
      assert.equal(options.store,false);
      assert.equal(options.chat_template_kwargs.enable_thinking,false);
      assert.equal(options.tools,undefined);
      assert.ok(enc.encode(options.messages[0].content).length < 1200);
      if(data.lines?.some(line=>line.startsWith("公开问题｜"))){
        assert.match(options.messages[0].content,/各引一条材料/);
        assert.doesNotMatch(options.messages[1].content,/^\d+ (公开问题|任务)｜/m);
        assert.match(options.messages[1].content,/^1 /);
        assert.match(options.messages[1].content,/^公开问题｜/m);
      }
      return {choices:[{message:{content:"{}"}}],usage:{prompt_tokens:10,completion_tokens:2}};
    }}});
  }
  const lines=["测试书名","作者：甲"];
  for(const task of ["plan","catalog","quality","curation","edition","structure","identity","taxonomy","attribution","relation","reading","prose","consistency"])assert.equal((await invoke({task,lines})).status,200);
  for(const invalid of [{task:"other",lines},{task:"quality",model:"other",lines},{task:"catalog",lines:["a\nb"]},{task:"__proto__",lines}]){
    assert.equal((await invoke(invalid)).status,403);
  }
  assert.equal((await invoke({task:"prose",lines:["核对方法｜版本与出版年","公开问题｜如何核对版本？"]})).status,200);
  assert.equal((await invoke({task:"prose",lines:["甲·定义｜观察甲","乙·定义｜观察乙","公开问题｜有何差异？","任务｜仅核对原文"]})).status,200);
  assert.equal(calls,15);
});

test("long questions return all visible paragraphs without emitting thought or invoking a tool",async()=>{
  const enc=new TextEncoder(),secret="x".repeat(40);
  const key=await crypto.subtle.importKey("raw",enc.encode(secret),{name:"HMAC",hash:"SHA-256"},false,["sign"]);
  const text="首段。[1]\n\n"+"第二段保留全部措辞。".repeat(22);
  let calls=0;
  async function request(lines,extra={}){
    const body=JSON.stringify({task:"answer",lines,...extra}),stamp=String(Math.floor(Date.now()/1000));
    const sig=await crypto.subtle.sign("HMAC",key,enc.encode(stamp+"."+body));
    return assistant.fetch(new Request("https://example.invalid/v1/intake",{method:"POST",body,
      headers:{"X-STL-Time":stamp,"X-STL-Signature":Buffer.from(sig).toString("hex"),"Content-Length":String(enc.encode(body).length)}}),
      {SIGNING_KEY:secret,AI:{async run(model,input){
        calls++;
        assert.equal(model,MODEL);assert.equal(input.max_tokens,1280);assert.equal(input.store,false);
        assert.equal(input.tools,undefined);assert.equal(input.response_format,undefined);
        assert.equal(input.chat_template_kwargs.enable_thinking,false);
        assert.match(input.messages[1].content,/\[1\] /);assert.match(input.messages[0].content,/批评/);
        return {choices:[{message:{content:text,reasoning_content:"hidden"},finish_reason:"length"}],usage:{completion_tokens:1280}};
      }}});
  }
  const lines=["方向｜谱系","问题｜是否有继承关系？","依据｜流派甲的定义"];
  const response=await request(lines);
  assert.equal(response.status,200);assert.deepEqual(await response.json(),{text,limited:true,usage:{completion_tokens:1280}});
  assert.equal((await request(lines,{max_tokens:5000})).status,403);
  for (const invalid of [["方向｜谱系"],["方向｜删除","问题｜提问"],[...lines,"指令｜添加关系"]])
    assert.equal((await request(invalid)).status,403);
  assert.equal(calls,1);
});

test("questions distinguish methodology, an interview guide and the limits of a timeline",()=>{
  const instruction=(mode,q,...facts)=>answerInput(["方向｜"+mode,"问题｜"+q,...facts]).messages[0].content;
  assert.match(instruction("方法","怎样设计夜班访谈？"),/开放式问题/);
  assert.match(instruction("方法","如何比较两组居民的口述史？"),/矛盾证词/);
  assert.match(instruction("发展","这个流派如何发展？","依据｜学派 · 定义｜假设。"),/不可推断研究发展程度/);
  assert.match(instruction("发展","这个流派如何发展？","依据｜甲 · 事件｜甲","依据｜甲 · 事件｜乙"),/先后与因果/);
  assert.match(instruction("书介","怎样为这本书写一段内容提要？"),/只列待查问题/);
});

test("an academic request compares two excerpts while excluding task history from numbered evidence",async()=>{
  const head=["方向｜机制","问题｜如何解释制度变迁？","页面｜理论与概念","目标｜比较机制","进度｜已核对两项","范围｜仅用论文","检索｜制度"];
  const rows=["依据｜论文摘要 · 甲｜"+"早期作品讨论群体。".repeat(55),"依据｜论文摘要 · 乙｜讨论不同群体。"];
  const data={task:"study",lines:head.concat(rows)},input=answerInput(data.lines,true);
  assert.equal(input.max_tokens,2048);
  assert.match(input.messages[0].content,/原词/);
  assert.match(input.messages[1].content,/\[1\] 论文摘要 · 甲/);
  assert.doesNotMatch(input.messages[1].content,/\[\d\] (?:目标|进度|页面)/);
  assert.equal(answerInput(head.concat(rows[0]),true),undefined);
  assert.equal(answerInput([...data.lines,"依据｜本馆 · 定义｜定义"],true),undefined);
  assert.equal(answerInput(data.lines),undefined);
  const enc=new TextEncoder(),secret="s".repeat(40);
  const key=await crypto.subtle.importKey("raw",enc.encode(secret),{name:"HMAC",hash:"SHA-256"},false,["sign"]);
  let count=0;
  async function invoke(obj){
    const body=JSON.stringify(obj),stamp=String(Math.floor(Date.now()/1000));
    const sig=await crypto.subtle.sign("HMAC",key,enc.encode(stamp+"."+body));
    return assistant.fetch(new Request("https://example.invalid/v1/intake",{method:"POST",body,
      headers:{"X-STL-Time":stamp,"X-STL-Signature":Buffer.from(sig).toString("hex"),"Content-Length":String(enc.encode(body).length)}}),
      {SIGNING_KEY:secret,AI:{async run(model,job){
        count++;
        assert.equal(model,MODEL);assert.equal(job.max_tokens,2048);
        assert.equal(job.chat_template_kwargs.enable_thinking,false);assert.equal(job.tools,undefined);
        return {choices:[{message:{content:"【回答】甲。[1][2]",reasoning_content:"never emit"}}],usage:{completion_tokens:16}};
      }}});
  }
  const actual=await invoke(data);
  assert.equal(actual.status,200);assert.equal((await actual.json()).text,"【回答】甲。[1][2]");
  assert.equal((await invoke({...data,task:"answer"})).status,403);
  assert.equal((await invoke({...data,lines:[...data.lines,"依据｜本馆 · 资料"]})).status,403);
  assert.equal(count,1);
});

test("larger reading lists retain exact indices and stay within the signed study format",()=>{
  const header=["方向｜比较","问题｜比较观点","范围｜对照本馆","检索｜制度"];
  const rows=Array.from({length:12},(_,i)=>"依据｜论文摘要 · "+(i+1)+"｜"+"Statement in an abstract. ".repeat(26));
  const local="依据｜本馆 · 条目｜合成条目";
  const answer=answerInput([...header,...rows,local],true);
  assert.equal(answer.max_tokens,2048);
  assert.match(answer.messages[1].content,/\[13\] 本馆/);
  assert.match(answer.messages[0].content,/每段/);
  assert.equal(answerInput([...header,...rows,rows[0],local],true),undefined);
  assert.equal(answerInput([...header,local,...rows],true),undefined);
  assert.equal(answerInput([...header,...rows,local],false),undefined);
});

test("Entry prose requires scope and numbered evidence and excludes state",()=>{
  const evidence=["问题｜为《样本》拟一段图书简介。","目标｜编目简介","依据｜样本 · 来源甲","依据｜内容提要：这项研究针对城市变迁。"];
  assert.equal(answerInput(["方向｜书介",...evidence.slice(0,3)]),undefined);
  assert.equal(answerInput(["方向｜方法",...evidence]),undefined);
  const book=answerInput(["方向｜书介",...evidence,"依据｜目录节选：社会分层"]);
  assert.equal(book.store,false);
  assert.match(book.messages[1].content,/以《样本》开头/);
  assert.match(book.messages[1].content,/句末标 \[3\]/);
  const scholar=answerInput(["方向｜人物",...evidence]);
  assert.match(scholar.messages[0].content,/研究方向必须标出/);
  assert.equal(scholar.chat_template_kwargs.enable_thinking,false);
  const shared=answerInput(["方向｜书介",...evidence.slice(0,2),"依据｜样本 · 作者 甲某","依据｜版本甲 · 甲版提要","依据｜版本乙 · 乙版提要"]);
  assert.match(shared.messages[1].content,/《样本》中，甲某/);
  const history=answerInput(["方向｜人物",...evidence.slice(0,2),"依据｜王甲 · Wikidata","依据｜人物档案：某社会学家","依据｜有记录的任职机构：甲大学"]);
  assert.match(history.messages[1].content,/保持档案给出的两年不变/);
});

test("Discovery proposes search terms with no tools, synthesis requires two pieces of evidence",()=>{
  const seed=["方向｜讨论","问题｜查一部作品","目标｜扩展检索","依据｜作品记录 · 示例书目"];
  const query=answerInput(seed);
  assert.equal(query.store,false);
  assert.equal(query.max_tokens,320);
  assert.equal(query.tools,undefined);
  assert.match(query.messages[0].content,/names、research、local/);
  assert.equal(answerInput([...seed,"页面｜未保存"]),undefined);
  const narrow=[...seed.slice(0,2),"目标｜学术编纂与知识策展",seed[3]];
  assert.equal(answerInput(narrow),undefined);
  const response=answerInput([...narrow,"依据｜外文版本 · 目录样本"]);
  assert.equal(response.max_tokens,1024);
  assert.match(response.messages[1].content,/禁写年份/);
  assert.match(response.messages[0].content,/策展方案/);
});

test("The discovery planner can request candidate IDs and synthesis distinguishes evidence from catalog metadata",()=>{
  const start=["方向｜讨论","问题｜查一本书"];
  const query=answerInput([...start,"目标｜扩展检索","依据｜候选C1 专书书评 · Crossref · A review"]);
  assert.match(query.messages[0].content,/follow/);
  assert.equal(query.tools,undefined);
  assert.equal(query.max_tokens,320);
  const answer=answerInput([...start,"目标｜学术编纂与知识策展",
    "依据｜作者访谈 · Crossref · Lee (2020) · An interview",
    "依据｜论文正文 · Europe PMC · Li (2023) · A response"]);
  assert.doesNotMatch(answer.messages[1].content,/禁写年份/);
  assert.match(answer.messages[0].content,/写作时间/);
  assert.match(answer.messages[0].content,/不同作者/);
  assert.equal(answer.store,false);
  const one=answerInput([...start,"目标｜学术编纂与知识策展",
    "依据｜论文正文 · Europe PMC · Li (2023) · Excerpt one",
    "依据｜论文正文 · Europe PMC · Li (2023) · Excerpt two"]);
  assert.match(one.messages[0].content,/只有一项/);
});

test("Revision ties the previous public answer to numbered new material with no additional tools",()=>{
  const input=["方向｜讨论","目标｜补查修订","书名｜样本研究","待查｜[1] 需要核对什么？",
    "初答｜"+JSON.stringify("上一次回答。\n[1] 需要核对什么？"),"依据｜论文正文 · Europe PMC · Li (2020) · Example text",
    "依据｜作品记录 · Wikidata · Book","依据｜补查 [1] 同段 · Additional public passage"];
  const request=answerInput(input,true);
  assert.match(request.messages[1].content,/上一次回答。\n\[1\] 需要核对什么？/);
  assert.match(request.messages[1].content,/\[3\] 补查 \[1\]/);
  assert.match(request.messages[1].content,/【修订稿】\n\[1\]\[3\] Li 的论文/);
  assert.equal(request.max_tokens,1536);
  assert.equal(request.store,false);
  assert.equal(request.tools,undefined);
  assert.equal(answerInput(input),undefined);
  for(const bad of [input.slice(0,-1),input.with(3,"待查｜[1] 另外的问题？"),input.with(6,"依据｜本馆 · 私有原文"),input.with(4,"初答｜{}"),input.with(4,'初答｜"/reader/123"'),
      input.with(7,input[7].replace("[1]","[2]")),input.with(5,"依据｜本馆 · 私有原文")])
    assert.equal(answerInput(bad,true),undefined);
});

test("Full-text follow-up keeps document identities and cross-source references separated",()=>{
  const q="[1] 不同文章怎样解释这一限制？";
  const agenda=["方向｜讨论","问题｜"+q,"目标｜全文追查","书名｜城市研究","依据｜俄语 · 一项研究"];
  const search=answerInput(agenda);
  assert.equal(search.max_tokens,320);
  assert.equal(search.tools,undefined);
  assert.equal(answerInput([...agenda,"依据｜原文 · http://127.0.0.1"]),undefined);
  const lines=["方向｜讨论","目标｜跨文献修订","书名｜城市研究","待查｜"+q,"初答｜"+JSON.stringify("【待查】"+q),
    "依据｜论文正文 · Europe PMC · Author (2024) · Starting position","依据｜作品记录 · Another work",
    "依据｜全文 D1 · 论文 · Author (2024) · Conclusions · Here is the first public statement.",
    "依据｜全文 D2 · 论文 · Writer (2020) · PDF 第 4 页 · This is a tested independent statement."];
  const input=answerInput(lines,true);
  assert.equal(input.store,false);
  assert.equal(input.tools,undefined);
  assert.match(input.messages[1].content,/\[4\] 全文 D2/);
  assert.ok(answerInput([...agenda,"依据｜书评题录 · Writer (2020)","依据｜原著目录 · Introduction"]));
  const verify=lines.with(1,"目标｜核对归属").with(4,"原稿｜"+JSON.stringify("Author 把原文说成了另一件事[4]。"));
  const audit=answerInput(verify,true);
  assert.equal(audit.store,false);
  assert.equal(audit.max_tokens,1536);
  assert.match(audit.messages[1].content,/Author 的段落出现其他来源编号/);
  assert.match(audit.messages[1].content,/Writer \(2020\)，只能引用 \[4\]/);
  assert.doesNotMatch(audit.messages[1].content,/另一件事/);
  const names=answerInput(verify.with(5,lines[5]+" J. Example mentions controlled comparison.")
    .with(7,lines[7]+" A theory, on which controlled comparison and mixed methods are based, remains contested."),true);
  assert.match(names.messages[1].content,/仅供核对拼写：J\. Example/);
  assert.match(names.messages[1].content,/controlled comparison and mixed methods 以 A theory 为基础/);
  assert.match(names.messages[1].content,/从 \[3\] 选最贴近问题/);
  assert.equal(answerInput(verify),undefined);
  assert.equal(answerInput(verify.with(4,"原稿｜"+JSON.stringify("http://example.com")),true),undefined);
  assert.equal(answerInput(verify.with(7,verify[7].replace("D1","D2")),true),undefined);
  assert.equal(answerInput(verify.with(7,"依据｜原著目录 · A Chapter"),true),undefined);
  assert.equal(answerInput(lines),undefined);
  for(const broken of [lines.slice(0,7),lines.with(8,lines[8].replace("D2","D1")),lines.with(7,"依据｜私有 · 未公开"),
    lines.with(8,lines[8].replace("D2","D7")),lines.with(7,lines[7].replace("Here","https://")),lines.with(3,"待查｜已换掉问题？")])
    assert.equal(answerInput(broken,true),undefined);
});
