import { ApiClient, ApiError } from './api';

export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';
export type JobKind = 'ingest' | 'validate' | 'compare' | 'approve' | 'process';
export type Job = {
  job_id: string; dataset_id: string; dataset_name: string; owner_id: string;
  request_id: string; kind: JobKind; schedule_id: string | null; target_submission_id: string | null;
  status: JobStatus; attempts: number; max_attempts: number; available_at: string;
  created_at: string; started_at: string | null; finished_at: string | null;
  result: Record<string, unknown> | null; error_code: string | null;
};
export type JobSummary = { counts: Partial<Record<JobStatus, number>>; oldest_due_at: string | null;
  nodes: { worker: number; scheduler: number } };
export type Schedule = { schedule_id: string; dataset_id: string; dataset_name: string;
  owner_id: string; interval_minutes: number; enabled: boolean; next_run_at: string;
  last_dispatch_at: string | null; last_status: string | null };

export function enqueueJob(api: ApiClient, base: string, task: {kind: JobKind} & Record<string, unknown>,
                           signal: AbortSignal, runAt?: string, requestId = crypto.randomUUID()) {
  return api.json<Job>(base + '/jobs', {method:'POST', signal, body:{
    request_id:requestId, task, ...(runAt ? {run_at:runAt} : {})
  }});
}

function pause(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve,reject)=>{
    signal.throwIfAborted();
    const abort=()=>{clearTimeout(timer);reject(signal.reason);};
    const timer=setTimeout(()=>{signal.removeEventListener('abort',abort);resolve();},ms);
    signal.addEventListener('abort',abort,{once:true});
  });
}

export async function waitForJob(api: ApiClient, base: string, job: Job, signal: AbortSignal,
                                  onStatus?: (job: Job)=>void): Promise<Record<string, unknown>> {
  const deadline=Date.now()+10*60_000;
  let failures=0;
  while(true) {
    signal.throwIfAborted();
    onStatus?.(job);
    if(job.status==='succeeded'&&job.result) return job.result;
    if(job.status==='failed'||job.status==='cancelled') {
      throw new Error(`Job ${job.status}: ${(job.error_code??'unknown').replace(/_/g,' ')}. See Jobs for details (${job.job_id.slice(0,8)}).`);
    }
    if(job.status!=='queued'&&job.status!=='running')throw new Error('Unexpected job state. Check Jobs.');
    if(Date.now()>=deadline)throw new Error('Job is still processing. Open Jobs to check its progress.');
    await pause(1000,signal);
    try {
      job=await api.get<Job>(base+'/jobs/'+encodeURIComponent(job.job_id),signal);
      failures=0;
    } catch(error) {
      if(signal.aborted)throw error;
      if(!(error instanceof ApiError)||![0,503].includes(error.status)||++failures>=5) {
        throw new Error('Could not check the job. It may still be running; open Jobs before retrying.');
      }
    }
  }
}

export function resultId(result: Record<string,unknown>, key: string): string {
  const id=result[key];
  if(typeof id!=='string'||!id)throw new Error('Job completed without the expected resource ID. Check Jobs.');
  return id;
}

export async function runJob(api: ApiClient, base: string, task: {kind: JobKind} & Record<string, unknown>,
                             signal: AbortSignal, onStatus?: (job:Job)=>void) {
  // A lost enqueue response is ambiguous. Retry once with the same key, never
  // invent a second intent. HTTP domain errors are not retried.
  const key=crypto.randomUUID();
  let job:Job;
  try {job=await enqueueJob(api,base,task,signal,undefined,key);}
  catch(error){
    if(signal.aborted||!(error instanceof ApiError)||![0,503].includes(error.status))throw error;
    await pause(1000,signal);
    job=await enqueueJob(api,base,task,signal,undefined,key);
  }
  return waitForJob(api,base,job,signal,onStatus);
}

export function canCancelJob(job: Job, accountId: string, role: string) {
  return job.status==='queued'&&(role==='admin'||(job.owner_id===accountId&&
    (job.kind==='approve'?role==='reviewer':role==='contributor')));
}
