import ast,os,pathlib,re,subprocess,collections
P=pathlib.Path
out=P('docs/weknora')
refs=collections.defaultdict(set);calls=collections.defaultdict(set)
files={}
for f in P('api').rglob('*.py'):
 if any(p.startswith(('migration','test','third_party','__')) for p in f.parts):continue
 text=f.read_text()
 try:t=ast.parse(text)
 except SyntaxError:continue
 files[f]=(text,t)
 for n in ast.walk(t):
  if isinstance(n,ast.ImportFrom) and n.module:refs[n.module.split('.')[-1]].add(str(f))
  if isinstance(n,ast.Call) and isinstance(n.func,ast.Name):calls[n.func.id].add(str(f))
targets='models knowledge_models discovery_index_models discovery_projection discovery_indexing discovery_sessions discovery_inference semantic_search semantic_search_v2 semantic_indexing semantic_reranker search_backend catalog_search scoped_search knowledge_sources knowledge_compilation knowledge_compilation_plan social_science_compilation intelligence_claim_voice publication_eligibility library_retrieval research_models indexing'.split()
with (out/'STL.tsv').open('w') as w:
 print('文件','入口及行号','静态导入方或同名调用候选（同名可能误报）','直接 Meili 标记行','与 Mac app/api 同文件比较',sep='\t',file=w)
 for f,(s,t) in sorted(files.items()):
  m=[str(i) for i,l in enumerate(s.splitlines(),1) if re.search(r'meili',l,re.I)]
  if not m and not(f.stem in targets or f.parent.name in ['retrieval','claims','query_lexicon','research'] or f.stem.startswith('intelligence_claim')):continue
  defs=[n for n in t.body if isinstance(n,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))]
  used=set(refs[f.stem])
  for n in defs:
   if len(n.name)>9 and not n.name.startswith('_'):used.update(calls[n.name])
  mac=P(os.environ['NAT'])/'app'/f
  print(f,','.join(f'{n.name}:{n.lineno}' for n in defs),','.join(sorted(used-{str(f)})),','.join(m),'相同' if mac.exists() and mac.read_bytes()==f.read_bytes() else '不同' if mac.exists() else '无',sep='\t',file=w)
with (out/'UPSTREAM.tsv').open('w') as w:
 print('版本','路径','入口及行号或路由','与另一版本比较',sep='\t',file=w)
 for root,ref in [('WK','WM'),('WM','WK')]:
  base=P(os.environ[root])
  for name in subprocess.check_output(['git','ls-files'],cwd=base,text=True).splitlines():
   if not name.endswith(('.go','.ts','.vue','.py','.yaml','.sql')) or any(a in name for a in ['_test.','test/','_pb','third_party','website-docs','i18n','.down.sql']):continue
   if not re.match(r'(internal/(router/routes_|infrastructure/chunker/|agent/prompts_wiki|types/(wiki|knowledge|chunk|search|memory|agent|source|model|task)|application/(service/(wiki_ingest|retriever|knowledge|model|memory|agent|graph|task)|repository/retriever/)|handler/(chat|knowledge|wiki|model|memory|agent|task))|frontend/src/(views/|router/|api/|components/.*(Wiki|Retriev|Chunk|Memory|Model|Task|Evaluation))|cli/|mcp-server/|docreader/|migrations/versioned/)',name):continue
   p=base/name;other=P(os.environ[ref])/name;s=p.read_text(errors='replace')
   if 'router/routes_' in name:pat=r'\.(?:GET|PUT|POST|PATCH|DELETE)\(.*'
   elif 'router/' in name:pat=r'path:.*'
   else:pat=r'^(?:func (?:\([^)]*\) )?|(?:export )?(?:async )?(?:function|class|type|def) )\w+'
   ns=[f'{x.group().strip()}:{i}' for i,l in enumerate(s.splitlines(),1) if (x:=re.search(pat,l.strip()))]
   print('v0.9.1' if root=='WK' else '3d8a814',name,','.join(ns),'独有' if not other.is_file() else '一致' if other.read_bytes()==p.read_bytes() else '变化',sep='\t',file=w)
