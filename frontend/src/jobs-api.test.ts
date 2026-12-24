import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiClient } from './api';
import { canCancelJob, enqueueJob, resultId, runJob, waitForJob, type Job } from './jobs-api';

const base='/workspaces/test';
const task={kind:'validate' as const,submission_id:'sub',contract_id:'contract'};
const job:Job={job_id:'job-123456',dataset_id:'dataset',dataset_name:'Inventory',owner_id:'owner',request_id:'request',
  kind:'validate',schedule_id:null,target_submission_id:'sub',status:'queued',attempts:0,max_attempts:3,
  available_at:'2026-01-01T00:00:00Z',created_at:'2026-01-01T00:00:00Z',started_at:null,finished_at:null,result:null,error_code:null};
const done:Job={...job,status:'succeeded',attempts:1,result:{validation_run_id:'run'}};
const response=(data:unknown,status=200)=>new Response(JSON.stringify(data),{status});
const signal=()=>new AbortController().signal;
afterEach(()=>vi.useRealTimers());

describe('durable job client',()=>{
  it('enqueues a scheduled request with a stable key and scoped endpoint',async()=>{
    const request=vi.fn<typeof fetch>().mockResolvedValueOnce(response(job,202));
    const key=crypto.randomUUID();
    await enqueueJob(new ApiClient({request}),base,task,signal(),'2026-01-01T00:00:00Z',key);
    expect(request.mock.calls[0]?.[0]).toBe('/api/v1'+base+'/jobs');
    expect(JSON.parse(String(request.mock.calls[0]?.[1]?.body))).toEqual({request_id:key,task,run_at:'2026-01-01T00:00:00Z'});
  });
  it('polls queued and running jobs until the durable result exists',async()=>{
    vi.useFakeTimers();
    const request=vi.fn<typeof fetch>().mockResolvedValueOnce(response({...job,status:'running'})).mockResolvedValueOnce(response(done));
    const status=vi.fn();
    const pending=waitForJob(new ApiClient({request}),base,job,signal(),status);
    await vi.advanceTimersByTimeAsync(2000);
    await expect(pending).resolves.toEqual(done.result);
    expect(status.mock.calls.map(([j])=>j.status)).toEqual(['queued','running','succeeded']);
  });
  it('replays an ambiguous enqueue using exactly the original request id',async()=>{
    vi.useFakeTimers();
    const request=vi.fn<typeof fetch>().mockRejectedValueOnce(new TypeError('offline')).mockResolvedValueOnce(response(done,202));
    const pending=runJob(new ApiClient({request}),base,task,signal());
    await vi.advanceTimersByTimeAsync(1000);
    await expect(pending).resolves.toEqual(done.result);
    expect(request.mock.calls[0]?.[1]?.body).toBe(request.mock.calls[1]?.[1]?.body);
  });
  it('does not retry permanent admission errors',async()=>{
    const request=vi.fn<typeof fetch>().mockResolvedValueOnce(response({},403));
    await expect(runJob(new ApiClient({request}),base,task,signal())).rejects.toMatchObject({status:403});
    expect(request).toHaveBeenCalledTimes(1);
  });
  it('stops UI polling on navigation without sending a cancellation request',async()=>{
    const controller=new AbortController();
    const request=vi.fn<typeof fetch>();
    const pending=waitForJob(new ApiClient({request}),base,job,controller.signal);
    const rejected=expect(pending).rejects.toMatchObject({name:'AbortError'});
    controller.abort();
    await rejected;
    expect(request).not.toHaveBeenCalled();
  });
  it('reports terminal failures and validates expected resource ids',async()=>{
    const api=new ApiClient();
    await expect(waitForJob(api,base,{...job,status:'failed',error_code:'invalid_job'},signal())).rejects.toThrow('Job failed: invalid job');
    await expect(waitForJob(api,base,{...job,status:'cancelled'},signal())).rejects.toThrow('Job cancelled');
    expect(resultId(done.result!,'validation_run_id')).toBe('run');
    expect(()=>resultId({},'validation_run_id')).toThrow('expected resource ID');
  });
  it('allows cancellation only for an eligible owner or administrator before claim',()=>{
    expect(canCancelJob(job,'owner','contributor')).toBe(true);
    expect(canCancelJob(job,'other','admin')).toBe(true);
    expect(canCancelJob(job,'owner','viewer')).toBe(false);
    expect(canCancelJob(job,'other','contributor')).toBe(false);
    expect(canCancelJob({...job,kind:'approve'},'owner','reviewer')).toBe(true);
    expect(canCancelJob({...job,status:'running'},'owner','admin')).toBe(false);
  });
});
