import { useEffect, useState } from 'react';
import { useAction, usePage, useQuery } from './hooks';
import { canCancelJob, type Job, type JobStatus, type JobSummary, type Schedule } from './jobs-api';
import { useScope } from './scope';
import { can, type Dataset } from './types';
import { Badge, Button, Confirm, Empty, ErrorBox, Field, Heading, Metric, Notice, Pager, Result, Section, Table, date, fmt, label, short } from './ui';

const statuses: JobStatus[]=['queued','running','succeeded','failed','cancelled'];
const kinds={ingest:'File ingestion',validate:'Validation',compare:'Historical comparison',approve:'Snapshot approval',process:'Validation & comparison'};

export function JobProgress({job}:{job:Job|null}) {
  const {navigate}=useScope();
  if(!job||!['queued','running'].includes(job.status))return null;
  return <Notice>Background job {short(job.job_id)} · {label(job.status)} · Attempt {job.attempts}/{job.max_attempts}.
    You can leave this page; processing continues. <button className="link" onClick={()=>navigate({page:'jobs'})}>View jobs</button></Notice>;
}

export function Jobs() {
  const [tab,setTab]=useState<'jobs'|'schedules'>('jobs');
  return <>
    <Heading title="Processing jobs" description="Monitor durable background work and configure recurring data checks."/>
    <nav className="tabs" aria-label="Processing sections"><button className={tab==='jobs'?'selected':''} onClick={()=>setTab('jobs')}>Job activity</button>
      <button className={tab==='schedules'?'selected':''} onClick={()=>setTab('schedules')}>Schedules</button></nav>
    {tab==='jobs'?<JobActivity/>:<Schedules/>}
  </>;
}

function JobActivity() {
  const {api,base}=useScope();
  const [filter,setFilter]=useState('');
  const totals=useQuery<JobSummary>(api,base+'/jobs/summary',true);
  const reload=totals.reload;
  useEffect(()=>{const id=setInterval(reload,5000);return()=>clearInterval(id);},[reload]);
  return <>
    <Result query={totals}>{s=><>
      <div className="metrics four">
        <Metric title="Queued" value={s.counts.queued??0} detail={s.oldest_due_at?'Oldest due: '+date(s.oldest_due_at):'No overdue work'} />
        <Metric title="Running" value={s.counts.running??0}/>
        <Metric title="Completed" value={s.counts.succeeded??0} tone="green"/>
        <Metric title="Failed" value={s.counts.failed??0} tone="red"/>
      </div>
      <Section title="Processing service">
        <div className="actions"><Badge value={s.nodes.worker?'active':'unavailable'}/><span>{fmt(s.nodes.worker)} live workers</span>
          <Badge value={s.nodes.scheduler?'active':'unavailable'}/><span>{fmt(s.nodes.scheduler)} live schedulers</span></div>
        {(!s.nodes.worker||!s.nodes.scheduler)&&<Notice tone="warning">Processing services are not fully available. Queued work is retained until a worker can claim it.</Notice>}
      </Section>
    </>}</Result>
    <Section title="Job history" subtitle="Status updates every five seconds. Failed jobs do not silently change accepted data." actions={
      <Field label="Filter status"><select value={filter} onChange={e=>setFilter(e.target.value)}><option value="">All statuses</option>{statuses.map(s=><option key={s} value={s}>{label(s)}</option>)}</select></Field>}>
      <JobList key={filter} filter={filter} refreshSummary={reload}/>
    </Section>
  </>;
}

function JobList({filter,refreshSummary}:{filter:string;refreshSummary:()=>void}) {
  const {api,base,account,workspace,navigate}=useScope();
  const q=usePage<Job>(api,base+'/jobs'+(filter?'?status='+filter:''),20,true);
  const [cancel,setCancel]=useState<Job|null>(null);
  const action=useAction();
  const reload=q.reload;
  useEffect(()=>{const id=setInterval(reload,5000);return()=>clearInterval(id);},[reload]);
  return <>
    <div className="actions"><Button onClick={()=>{q.reload();refreshSummary();}}>Refresh jobs</Button></div>
    <Result query={q}>{r=><>
      {r.items.length?<Table label="Processing jobs" headers={['Job / dataset','Status','Attempts','Available / completed','Result','']}>
        {r.items.map(j=><tr key={j.job_id}>
          <td><strong>{kinds[j.kind]}</strong><small className="subline">{j.dataset_name}</small><small className="subline mono" title={j.job_id}>{short(j.job_id)}{j.schedule_id?' · Scheduled':''}</small></td>
          <td><Badge value={j.status}/>{j.error_code&&<small className="subline break">{label(j.error_code)}</small>}</td>
          <td>{j.attempts} / {j.max_attempts}</td><td>{date(j.available_at)}{j.finished_at&&<small className="subline">Finished {date(j.finished_at)}</small>}</td>
          <td>{j.result&&<><span>{typeof j.result.snapshot_version==='number'?'Snapshot v'+j.result.snapshot_version:j.result.skipped?'Already processed':j.result.outcome?label(String(j.result.outcome)):'Completed'}</span>
            {typeof j.result.projection_outcome==='string'&&<small className="subline">Projection: {label(j.result.projection_outcome)}</small>}</>}</td>
          <td><div className="actions"><Button kind="ghost" onClick={()=>{const sub=j.result?.submission_id??j.target_submission_id;
            navigate(typeof sub==='string'?{page:'submission',datasetId:j.dataset_id,submissionId:sub}:{page:'dataset',datasetId:j.dataset_id,tab:'submissions'});}}>Open dataset</Button>
            {canCancelJob(j,account.account_id,workspace.role)&&<Button kind="danger" onClick={()=>{setCancel(j);action.clear();}}>Cancel job</Button>}</div></td>
        </tr>)}</Table>:<Empty title="No processing jobs" detail="Files, validation, comparison and approvals appear here when queued."/>}
      <Pager offset={q.offset} count={r.items.length} more={r.next_offset!==null} previous={q.previous} next={q.next}/>
    </>}</Result>
    {cancel&&<Confirm title="Cancel this queued job?" actionLabel="Cancel job" danger busy={action.busy} cancel={()=>setCancel(null)}
      confirm={()=>action.run(signal=>api.json(base+'/jobs/'+cancel.job_id+'/cancel',{method:'POST',signal}),()=>{setCancel(null);q.reload();refreshSummary();})}>
      <p>Cancellation is only possible before a worker claims the job. Existing accepted data is unchanged.</p><ErrorBox error={action.error}/>
    </Confirm>}
  </>;
}

function Schedules() {
  const {api,base,workspace}=useScope();
  const q=usePage<Schedule>(api,base+'/schedules',20,true);
  const ds=usePage<Dataset>(api,base+'/datasets',100);
  const [selected,setSelected]=useState('');
  const [minutes,setMinutes]=useState(60);
  const [enabled,setEnabled]=useState(true);
  const [first,setFirst]=useState('');
  const [notice,setNotice]=useState(false);
  const action=useAction();
  const editable=can(workspace.role,'manage');
  const reload=q.reload;
  useEffect(()=>{const id=setInterval(reload,10000);return()=>clearInterval(id);},[reload]);
  return <>
    {notice&&<Notice tone="success">Dataset schedule saved.</Notice>}
    {editable&&<Section title="Configure a dataset schedule" subtitle="Process the oldest unvalidated incoming file against the latest contract. Never approves automatically.">
      <form onSubmit={e=>{e.preventDefault();action.run(signal=>api.json(base+'/datasets/'+encodeURIComponent(selected)+'/schedule',{method:'PUT',signal,body:{
        interval_minutes:minutes,enabled,...(first?{first_run_at:new Date(first).toISOString()}:{})
      }}),()=>{setNotice(true);q.first();});}}>
        <Result query={ds}>{r=><><Field label="Schedule dataset"><select required value={selected} onChange={e=>{setSelected(e.target.value);setNotice(false);}} disabled={action.busy}>
          <option value="">Choose dataset</option>{selected&&!r.items.some(d=>d.dataset_id===selected)&&<option value={selected}>Previously selected dataset</option>}
          {r.items.map(d=><option key={d.dataset_id} value={d.dataset_id}>{d.name}</option>)}</select></Field>
          {(ds.offset>0||r.next_offset!==null)&&<Pager offset={ds.offset} count={r.items.length} more={r.next_offset!==null} previous={ds.previous} next={ds.next}/>}</>}</Result>
        <div className="form-grid"><Field label="Interval (minutes)" hint="1 to 10,080 minutes"><input type="number" min={1} max={10080} required value={minutes} onChange={e=>setMinutes(Number(e.target.value))}/></Field>
          <Field label="First run (optional)" hint="Local time; leave blank to run when saved"><input type="datetime-local" value={first} onChange={e=>setFirst(e.target.value)}/></Field></div>
        <label className="checkline"><input type="checkbox" checked={enabled} onChange={e=>setEnabled(e.target.checked)}/>Enable recurring schedule</label>
        <ErrorBox error={action.error}/><Button kind="primary" type="submit" disabled={action.busy||!selected||!Number.isInteger(minutes)||minutes<1||minutes>10080}>Save schedule</Button>
      </form>
    </Section>}
    <Section title="Recurring schedules" actions={<Button onClick={q.reload}>Refresh schedules</Button>}>
      <Result query={q}>{r=><>
        {r.items.length?<Table label="Processing schedules" headers={['Dataset','Frequency','State','Next run','Last dispatch','']}>{r.items.map(s=><tr key={s.schedule_id}>
          <td><strong>{s.dataset_name}</strong></td><td>Every {fmt(s.interval_minutes)} min</td><td><Badge value={s.enabled?'active':'paused'}/></td>
          <td>{s.enabled?date(s.next_run_at):'—'}</td><td>{s.last_status?label(s.last_status):'Not dispatched'}<small className="subline">{date(s.last_dispatch_at)}</small></td>
          <td>{editable&&<Button kind="ghost" onClick={()=>{setSelected(s.dataset_id);setMinutes(s.interval_minutes);setEnabled(s.enabled);setFirst('');setNotice(false);}}>Edit schedule</Button>}</td>
        </tr>)}</Table>:<Empty title="No recurring schedules" detail={editable?'Configure a dataset to begin processing incoming files on a fixed interval.':'An administrator can configure recurring schedules.'}/>}
        <Pager offset={q.offset} count={r.items.length} more={r.next_offset!==null} previous={q.previous} next={q.next}/>
      </>}</Result>
    </Section>
  </>;
}
