import assert from 'node:assert/strict';
import test from 'node:test';
import { R2MultipartUploadManager } from '../lib/r2-multipart-upload.ts';
import { r2TransferProgress } from '../lib/ingestion-staging-status.ts';

test('reopened batches use confirmed part bytes until R2 completion', () => {
  const session={staging_status:'uploading',file_size:100,completed_parts:[{size:35}]};
  assert.equal(r2TransferProgress(session),35);
  assert.equal(r2TransferProgress({...session,completed_parts:[{size:100}]}),99);
  assert.equal(r2TransferProgress({...session,staging_status:'import_failed'}),100);
  assert.equal(r2TransferProgress({...session,completed_parts:[]}),0);
});

test('busy control requests retry the same body and recheck the owner', async t => {
  const originalFetch = globalThis.fetch;
  const originalTimeout = globalThis.setTimeout;
  const calls = [];
  let requests = 0;
  globalThis.setTimeout = (callback, delay, ...args) => originalTimeout(callback, delay === 2000 ? 0 : delay, ...args);
  globalThis.fetch = async (url, options) => {
    calls.push({url:String(url), body:options?.body});
    if (String(url).includes('/auth/me/')) return new Response(JSON.stringify({id:1}), {status:200});
    requests += 1;
    return new Response(JSON.stringify(requests === 1 ? {detail:'capacity full'} : {upload_session_id:'same-session'}), {status: requests === 1 ? 429 : 200});
  };
  t.after(() => {globalThis.fetch=originalFetch;globalThis.setTimeout=originalTimeout;});
  const manager = new R2MultipartUploadManager();
  manager.bindOwner('1');
  const task = manager.newTask(new File(['%PDF'], 'test.pdf'), 'batch', 'token', '');
  const result = await manager.request(task, '/ingestion/uploads/r2/init/', {method:'POST',body:'{"client_token":"same"}'});
  assert.equal(result.upload_session_id, 'same-session');
  const uploads = calls.filter(call=>call.url.includes('/r2/init/'));
  assert.equal(uploads.length, 2);
  assert.equal(uploads[0].body, uploads[1].body);
  assert.equal(calls.filter(call=>call.url.includes('/auth/me/')).length, 3);
});

test('a resumable server session does not disguise a failed browser transfer as running', () => {
  const manager = new R2MultipartUploadManager();
  manager.bindOwner('1');
  const task = manager.newTask(new File(['%PDF'], 'test.pdf'), 'batch', 'token', 'session');
  task.status='failed';task.error='request failed';task.message='upload failed';
  manager.tasks.set(task.taskId,task);
  manager.hydrateSessions([{upload_session_id:'session',staging_status:'uploading',error_message:''}]);
  assert.equal(manager.snapshots()[0].status,'failed');
  assert.equal(manager.snapshots()[0].error,'request failed');
});

test('resume signs only missing parts from the original cloud session', async () => {
  const manager = new R2MultipartUploadManager();
  const file = new File(['0123456789'], 'resume.pdf');
  const session = {
    upload_session_id: 'saved-session', batch_id: 'old-batch', client_token: 'file-token',
    source_filename: file.name, file_size: file.size, part_size: 5, total_parts: 2,
    completed_parts: [{part_number: 1, size: 5, etag: 'first'}], staging_status: 'uploading',
  };
  const endpoint = '/ingestion/uploads/r2/saved-session/';
  const requests = [];
  manager.request = async (_task, path, options) => {
    requests.push(path);
    if (path === endpoint) return session;
    if (path === endpoint + 'parts/sign/') {
      assert.deepEqual(JSON.parse(options.body).part_numbers, [2]);
      return {parts: [{part_number: 2, size: 5, url: 'test-signed-part'}]};
    }
    assert.equal(path, endpoint + 'complete/');
    assert.deepEqual(JSON.parse(options.body).parts, [
      {part_number: 1, etag: 'first'}, {part_number: 2, etag: 'second'},
    ]);
    return {...session, staging_status: 'uploaded'};
  };
  manager.uploadPart = async (_task, part, url) => {
    assert.equal(part.partNumber, 2);
    assert.equal(url, 'test-signed-part');
    part.etag = 'second';
    part.status = 'completed';
  };
  const result = await manager.resume(file, session, '1');
  assert.equal(result.upload_session_id, session.upload_session_id);
  assert.deepEqual(requests, [endpoint, endpoint + 'parts/sign/', endpoint + 'complete/']);
});

test('ten parts share one signature request and refill open slots before a slow part finishes', async () => {
  const manager = new R2MultipartUploadManager();
  const file = new File(['x'.repeat(49)], 'parallel.pdf');
  const session = {upload_session_id:'s',batch_id:'b',client_token:'t',source_filename:file.name,
    file_size:file.size,part_size:5,total_parts:10,sign_part_batch_size:12,completed_parts:[],staging_status:'uploading'};
  let outstanding=0,peak=0,signs=0;
  let release;
  const slow=new Promise(resolve=>{release=resolve;});
  const done=[];
  manager.request=async (_task,path,opts)=>{
    if(path.endsWith('/s/'))return session;
    if(path.endsWith('/parts/sign/')){
      signs++;
      const ns=JSON.parse(opts.body).part_numbers;
      return {parts:ns.map(n=>({part_number:n,size:n===10?4:5,url:"signed-"+n,expires_in:900}))};
    }
    assert.ok(path.endsWith('/complete/'));
    assert.deepEqual(JSON.parse(opts.body).parts.map(p=>p.part_number),[1,2,3,4,5,6,7,8,9,10]);
    assert.equal(done.length,10);
    return {...session,staging_status:'uploaded'};
  };
  manager.uploadPart=async (_task,p,url)=>{
    assert.equal(url,'signed-'+p.partNumber);
    outstanding++;peak=Math.max(peak,outstanding);
    if(p.partNumber===1)await slow;
    else await Promise.resolve();
    done.push(p.partNumber);
    if(p.partNumber===4)release();
    outstanding--;p.etag='e'+p.partNumber;p.status='completed';
  };
  await manager.resume(file,session,'1');
  assert.equal(peak,3);
  assert.equal(signs,1);
  assert.ok(done.indexOf(4)<done.indexOf(1));
});

test('retrying a lost receipt does not send a successful part twice', async t=>{
  const manager=new R2MultipartUploadManager();
  const file=new File(['abcde'],'receipt.pdf');
  manager.bindOwner('1');
  const task=manager.newTask(file,'batch','token','s');
  manager.applySession(task,{total_parts:1,file_size:5,part_size:5,completed_parts:[],batch_id:'batch',upload_session_id:'s'});
  let puts=0,confirms=0;
  const original=globalThis.setTimeout;
  globalThis.setTimeout=(fn,delay,...args)=>original(fn,delay===750?0:delay,...args);
  t.after(()=>{globalThis.setTimeout=original});
  manager.putPart=async ()=>{puts++;return 'receipt';};
  manager.reportPartFailure=async()=>{};
  manager.request=async(_t,path,opts)=>{
    assert.ok(path.endsWith('parts/confirm/'));
    assert.equal(JSON.parse(opts.body).etag,'receipt');
    if(++confirms===1)throw Error("missing confirmation");
  };
  await manager.uploadPart(task,task.parts[0],'signed-part');
  assert.equal(puts,1);assert.equal(confirms,2);assert.equal(task.parts[0].status,'completed');
});
