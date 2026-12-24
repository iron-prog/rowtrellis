import { useState } from 'react';
import { paginated } from './api';
import { useAction, usePage, useQuery } from './hooks';
import { MAX_JSON } from './mapping';
import { useScope } from './scope';
import { enqueueJob, runJob, resultId, type Job } from './jobs-api';
import { JobProgress } from './jobs';
import { can, type ContractDetail, type ContractVersion, type Dataset, type Decision, type DecisionItem, type History, type Page, type Queue, type Snapshot, type Submission, type Supplier, type Tab, type Validation, type ValidationRun, type Comparison, type ComparisonItem } from './types';
import { Button, Badge, Confirm, Details, Empty, ErrorBox, Field, Heading, Json, Notice, Pager, Result, Section, Table, date, fmt, label, short } from './ui';
import { UploadForm } from './upload';
import { ComparisonReport, DecisionControl, DecisionDetails, NormalizationReport, SnapshotDetails, ValidationReport } from './reports';

const tabs: {id:Tab;title:string}[]=[{id:'submissions',title:'Submissions'},{id:'contracts',title:'Contracts'},{id:'review',title:'Review queue'},{id:'snapshots',title:'Snapshots'},{id:'decisions',title:'Decisions'}];
export function DatasetView({id,tab}:{id:string;tab:Tab}){
  const {api,base,navigate}=useScope();
  const query=useQuery<Dataset>(api,base+'/datasets/'+id);
  return <Result query={query}>{d=><>
    <Heading title={d.name} description={'Dataset slug: '+d.slug} crumb={<button className="link" onClick={()=>navigate({page:'datasets'})}>← Datasets</button>}>
      <SupplierName id={d.supplier_id}/>
      <Button onClick={query.reload}>Refresh</Button>
    </Heading>
    <nav className="tabs" aria-label="Dataset sections">{tabs.map(t=><button key={t.id} className={t.id===tab?'selected':''} aria-current={t.id===tab?'page':undefined} onClick={()=>navigate({page:'dataset',datasetId:id,tab:t.id})}>{t.title}</button>)}</nav>
    {tab==='submissions'?<Submissions id={id}/>:tab==='contracts'?<Contracts id={id}/>:tab==='review'?<ReviewQueue id={id}/>:tab==='snapshots'?<Snapshots id={id}/>:<Decisions id={id}/>}
  </>}</Result>;
}
function SupplierName({id}:{id:string}){
  const {api,base}=useScope();const q=useQuery<Supplier>(api,base+'/suppliers/'+id);
  return q.data?<span className="muted">Supplier: {q.data.name}</span>:null;
}
function Submissions({id}:{id:string}){
  const {api,base,workspace,navigate}=useScope();
  const list=usePage<Submission>(api,base+'/datasets/'+id+'/submissions');
  const [upload,setUpload]=useState(false);
  return <>
    {upload&&<UploadForm datasetId={id} close={()=>setUpload(false)} uploaded={submissionId=>navigate({page:'submission',datasetId:id,submissionId})}/>}
    <Section title="Incoming files" subtitle="Each upload retains the original file and its normalized records." actions={<>
      <Button onClick={list.reload}>Refresh</Button>{can(workspace.role,'write')&&!upload&&<Button kind="primary" onClick={()=>setUpload(true)}>+ Upload file</Button>}</>}>
      <Result query={list}>{data=><>
        {data.items.length?<Table label="Dataset submissions" headers={['Original file','Feed','Status','Received','']}>{data.items.map(s=><tr key={s.submission_id}>
          <td><button className="link strong" onClick={()=>navigate({page:'submission',datasetId:id,submissionId:s.submission_id})}>{s.original_name}</button><small className="subline">{fmt(s.byte_size)} bytes</small></td><td>{label(s.feed_mode)}</td><td><Badge value={s.status}/></td><td>{date(s.created_at)}</td>
          <td><Button kind="ghost" onClick={()=>navigate({page:'submission',datasetId:id,submissionId:s.submission_id})}>Open →</Button></td>
        </tr>)}</Table>:<Empty title="No files submitted" detail={can(workspace.role,'write')?'Upload a CSV or XLSX to create the first submission.':'A contributor or administrator can upload data.'}/>}
        <Pager offset={list.offset} count={data.items.length} more={data.next_offset!==null} previous={list.previous} next={list.next}/>
      </>}</Result>
    </Section>
  </>;
}
const exampleContract=JSON.stringify({schema_version:1,fields:[{name:'sku',kind:'string'},{name:'price',kind:'decimal'}],primary_key:['sku'],rules:[{id:'nonnegative-price',kind:'range',field:'price',minimum:'0.00'}]},null,2);
function Contracts({id}:{id:string}){
  const {api,base,workspace}=useScope();const path=base+'/datasets/'+id+'/contracts';
  const list=usePage<ContractVersion>(api,path);
  const [show,setShow]=useState(false);const [selected,setSelected]=useState<string|null>(null);
  const [document,setDocument]=useState(exampleContract);const [confirm,setConfirm]=useState(false);
  const [notice,setNotice]=useState(false);const action=useAction();
  return <>
    {notice&&<Notice tone="success">Contract published or matched an existing version. Refresh validation against the latest contract before acceptance.</Notice>}
    {show&&<Section title="Publish a data contract" subtitle="Contracts are immutable and versioned." actions={<Button onClick={()=>{setShow(false);setConfirm(false);}} disabled={action.busy}>Close</Button>}>
      <form onSubmit={e=>{e.preventDefault();action.run(async()=>{
        if(new TextEncoder().encode(document).length>MAX_JSON)throw new Error('Contract exceeds 256 KiB.');
        const parsed:unknown=JSON.parse(document);
        if(!parsed||typeof parsed!=='object'||Array.isArray(parsed))throw new Error('Enter a JSON object.');
        return true;
      },()=>setConfirm(true));}}>
        <div className="form-grid"><Field label="Import contract JSON"><input type="file" accept=".json,application/json" disabled={action.busy||confirm} onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)action.run(async()=>{if(f.size>MAX_JSON)throw new Error('Contract exceeds 256 KiB.');return f.text();},setDocument);}}/></Field><div className="contract-hint">Fields, primary keys and rules are validated server-side. Supported rule kinds: range, allowed, length, unique and compare.</div></div>
        <Field label="Contract document (JSON)"><textarea className="editor mono" rows={16} spellCheck={false} value={document} disabled={action.busy||confirm} onChange={e=>setDocument(e.target.value)}/></Field>
        <ErrorBox error={action.error}/>
        {!confirm?<Button type="submit" kind="primary" disabled={action.busy}>Review publication</Button>:
          <Confirm title="Publish this contract?" actionLabel="Publish contract" busy={action.busy} cancel={()=>setConfirm(false)} confirm={()=>action.run(signal=>api.json<{contract_id:string}>(path,{method:'POST',signal,rawJson:document}),result=>{setConfirm(false);setShow(false);setSelected(result.contract_id);setNotice(true);list.first();})}>
            <p>Publishing a new version may require pending submissions to be revalidated before approval. Existing snapshots remain unchanged.</p>
          </Confirm>}
      </form>
    </Section>}
    <Section title="Contract versions" actions={<><Button onClick={list.reload}>Refresh</Button>{can(workspace.role,'manage')&&!show&&<Button kind="primary" onClick={()=>{setShow(true);setNotice(false);}}>+ Publish contract</Button>}</>}>
      <Result query={list}>{data=><>
        {data.items.length?<Table label="Contract versions" headers={['Version','Contract ID','Published','']}>{data.items.map(c=><tr key={c.contract_id}><td><strong>v{c.version}</strong>{list.offset===0&&data.items[0]===c&&<small className="subline">Latest</small>}</td><td className="mono">{short(c.contract_id)}</td><td>{date(c.created_at)}</td><td><Button kind="ghost" onClick={()=>setSelected(c.contract_id)}>View contract</Button></td></tr>)}</Table>:<Empty title="No contract published" detail="An administrator can publish a schema and business rules for this dataset."/>}
        <Pager offset={list.offset} count={data.items.length} more={data.next_offset!==null} previous={list.previous} next={list.next}/>
      </>}</Result>
    </Section>
    {selected&&<Section title="Contract details" actions={<Button onClick={()=>setSelected(null)}>Close</Button>}><ContractView key={selected} id={selected}/></Section>}
  </>;
}
function ContractView({id}:{id:string}){
  const {api,base}=useScope();const q=useQuery<ContractDetail>(api,base+'/contracts/'+id);
  return <Result query={q}>{r=><><h3>Version {r.version}</h3><p className="muted">Large integers are rendered as strings to preserve exact digits.</p><Json value={r.rules}/></>}</Result>;
}
function ReviewQueue({id}:{id:string}){
  const {api,base,navigate}=useScope();
  const [offset,setOffset]=useState(0);
  const q=useQuery<Queue>(api,paginated(base+'/datasets/'+id+'/review-queue',offset));
  return <Section title="Pending review" subtitle="Latest validated submissions, including blocked items requiring rejection or correction." actions={<Button onClick={q.reload}>Refresh</Button>}>
    <Result query={q}>{r=><>
      {r.pending.length?<Table label="Review queue" headers={['Submission','Status','Validation','Comparison','']}>{r.pending.map(item=><tr key={item.submission_id}>
        <td className="mono">{short(item.submission_id)}</td><td><Badge value={item.status}/></td><td><Badge value={item.validation_outcome}/></td>
        <td>{item.comparison_id?<><Badge value={item.projection_outcome}/><small className="subline">{item.baseline_kind}</small></>:'Not compared'}</td>
        <td><Button kind="ghost" onClick={()=>navigate({page:'submission',datasetId:id,submissionId:item.submission_id})}>Review evidence →</Button></td>
      </tr>)}</Table>:<Empty title="No pending submissions" detail="Validated files requiring a decision appear here."/>}
      <Pager offset={offset} count={r.pending.length} more={r.next_offset!==null} previous={()=>setOffset(o=>Math.max(0,o-20))} next={()=>setOffset(r.next_offset!)}/>
    </>}</Result>
  </Section>;
}
function Snapshots({id}:{id:string}){
  const {api,base}=useScope();const [offset,setOffset]=useState(0);const [selected,setSelected]=useState<string|null>(null);
  const q=useQuery<History>(api,paginated(base+'/datasets/'+id+'/snapshots',offset));
  return <>
    <Section title="Accepted history" subtitle="Immutable snapshots; the current head is the authoritative dataset." actions={<Button onClick={q.reload}>Refresh</Button>}>
      <Result query={q}>{r=><>
        {r.snapshots.length?<Table label="Snapshot history" headers={['Version','Status','Rows','Accepted at','']}>{r.snapshots.map(s=><tr key={s.snapshot_id}>
          <td><strong>{s.version===null?'Legacy':'v'+s.version}</strong><small className="subline mono">{short(s.snapshot_id)}</small></td>
          <td>{s.snapshot_id===r.head_snapshot_id?<Badge value="accepted"/>:<span className="muted">Historical</span>}</td>
          <td>{fmt(s.row_count)}</td><td>{date(s.created_at)}</td><td><Button kind="ghost" onClick={()=>setSelected(s.snapshot_id)}>View snapshot</Button></td>
        </tr>)}</Table>:<Empty title="No accepted snapshots" detail="An eligible comparison must be approved to publish the first snapshot."/>}
        <Pager offset={offset} count={r.snapshots.length} more={r.next_offset!==null} previous={()=>setOffset(n=>Math.max(0,n-20))} next={()=>setOffset(r.next_offset!)}/>
      </>}</Result>
    </Section>
    {selected&&<Section title="Snapshot details" actions={<Button onClick={()=>setSelected(null)}>Close</Button>}><SnapshotDetails id={selected} key={selected}/></Section>}
  </>;
}
function Decisions({id}:{id:string}){
  const {api,base}=useScope();const q=usePage<DecisionItem>(api,base+'/datasets/'+id+'/decisions');
  const [selected,setSelected]=useState<string|null>(null);
  return <>
    <Section title="Decision history" actions={<Button onClick={q.reload}>Refresh</Button>}>
      <Result query={q}>{r=><>
        {r.items.length?<Table label="Decisions" headers={['Decision','Reviewer','Validation','Date','']}>{r.items.map(d=><tr key={d.decision_id}>
          <td><Badge value={d.decision}/></td><td className="break">{d.actor}</td><td className="mono">{short(d.validation_run_id)}</td><td>{date(d.created_at)}</td><td><Button kind="ghost" onClick={()=>setSelected(d.decision_id)}>View decision</Button></td>
        </tr>)}</Table>:<Empty title="No review decisions yet"/>}
        <Pager offset={q.offset} count={r.items.length} more={r.next_offset!==null} previous={q.previous} next={q.next}/>
      </>}</Result>
    </Section>
    {selected&&<Section title="Decision details" actions={<Button onClick={()=>setSelected(null)}>Close</Button>}><DecisionDetails key={selected} id={selected}/></Section>}
  </>;
}
export function SubmissionView({datasetId,submissionId}:{datasetId:string;submissionId:string}){
  const {api,base,navigate}=useScope();
  const q=useQuery<Submission>(api,base+'/submissions/'+submissionId);
  const [showNormalization,setShowNormalization]=useState(true);
  const [notice,setNotice]=useState<Decision|null>(null);
  const download=useAction();
  return <Result query={q}>{s=><>
    <Heading title={s.original_name} description={`${label(s.feed_mode)} feed · ${fmt(s.byte_size)} bytes · Received ${date(s.created_at)}`} crumb={<button className="link" onClick={()=>navigate({page:'dataset',datasetId,tab:'submissions'})}>← Dataset submissions</button>}>
      <Badge value={s.status}/><Button onClick={q.reload}>Refresh</Button><Button onClick={()=>download.run(signal=>api.download(base+'/submissions/'+submissionId+'/original',s.original_name,signal))} disabled={download.busy}>{download.busy?'Downloading…':'Download original'}</Button>
    </Heading>
    <ErrorBox error={download.error}/>
    {notice&&<Notice tone="success">Submission {notice.decision}. {notice.snapshot_version!==null?'Published snapshot v'+notice.snapshot_version+'.':''} <button className="link" onClick={()=>navigate({page:'dataset',datasetId,tab:notice.snapshot_id?'snapshots':'decisions'})}>View history</button></Notice>}
    <div className="pipeline" aria-label="Submission workflow">
      <div className="pipeline-step complete"><span>1</span><strong>Staged</strong><small>Source retained</small></div>
      <div className={'pipeline-step '+(s.latest_validation_run_id?'complete':'current')}><span>2</span><strong>Validation</strong><small>{s.latest_validation_run_id?'Run recorded':'Not validated'}</small></div>
      <div className={'pipeline-step '+(['accepted','rejected'].includes(s.status)?'complete':'')}><span>3</span><strong>Comparison & review</strong><small>{['accepted','rejected'].includes(s.status)?label(s.status):'Pending decision'}</small></div>
    </div>
    <Section title="Source details" actions={<Button onClick={()=>setShowNormalization(!showNormalization)}>{showNormalization?'Hide normalization':'Show normalization'}</Button>}>
      <dl className="facts"><dt>Submission ID</dt><dd className="mono break">{s.submission_id}</dd><dt>SHA-256</dt><dd className="mono break">{s.sha256}</dd></dl>
    </Section>
    {showNormalization&&<NormalizationReport id={submissionId}/>}
    <ValidationWorkflow key={s.submission_id+':'+(s.latest_validation_run_id??'none')+':'+s.status} submission={s} reload={q.reload} onDecision={d=>{setNotice(d);q.reload();}}/>
  </>}</Result>;
}
function ValidationWorkflow({submission,reload,onDecision}:{submission:Submission;reload:()=>void;onDecision:(d:Decision)=>void}){
  const {api,base,workspace}=useScope();
  const path=base+'/submissions/'+submission.submission_id+'/validations';
  const list=usePage<ValidationRun>(api,path);
  const contracts=useQuery<Page<ContractVersion>>(api,base+'/datasets/'+submission.dataset_id+'/contracts?limit=100');
  const [contract,setContract]=useState('');
  const [selected,setSelected]=useState<string|null>(submission.latest_validation_run_id);
  const action=useAction();
  const [job,setJob]=useState<Job|null>(null);
  const [runAt,setRunAt]=useState('');
  const [scheduled,setScheduled]=useState<Job|null>(null);
  const final=['accepted','rejected'].includes(submission.status);
  const version=contract||contracts.data?.items[0]?.contract_id||'';
  return <>
    <Section title="Business validation" subtitle="Validate normalized data against a published contract.">
      {!final&&can(workspace.role,'write')&&<>
        <Result query={contracts}>{r=>r.items.length?<form className="inline-form" onSubmit={e=>{e.preventDefault();action.run(signal=>runJob(api,base,{kind:'validate',submission_id:submission.submission_id,contract_id:version},signal,setJob),v=>{setSelected(resultId(v,'validation_run_id'));reload();});}}>
          <Field label="Contract version"><select value={version} onChange={e=>setContract(e.target.value)} disabled={action.busy}>{r.items.map((c,i)=><option key={c.contract_id} value={c.contract_id}>v{c.version}{i===0?' (latest)':''}</option>)}</select></Field><Button kind="primary" type="submit" disabled={action.busy||!version}>{action.busy?'Validating…':'Run validation'}</Button>
        </form>:<Notice tone="warning">Publish a contract before running validation.</Notice>}</Result>
        {version&&<div className="schedule-inline"><Field label="Run pipeline at (optional)" hint="Leave blank to queue immediately. Uses the selected contract."><input type="datetime-local" value={runAt} onChange={e=>setRunAt(e.target.value)}/></Field>
          <Button disabled={action.busy||!version} onClick={()=>action.run(signal=>enqueueJob(api,base,{kind:'process',submission_id:submission.submission_id,contract_id:version},signal,runAt?new Date(runAt).toISOString():undefined),setScheduled)}>Queue validation & comparison</Button></div>}
        {scheduled&&<Notice tone="success">Pipeline queued. <button className="link" onClick={()=>reload()}>Refresh submission</button> or check Jobs.</Notice>}
        <JobProgress job={job}/><ErrorBox error={action.error}/>
      </>}
      {final&&<Notice>This submission has a final decision. Historical validation remains available.</Notice>}
      <Result query={list}>{r=><>
        {r.items.length?<Table label="Validation runs" headers={['Run','Outcome','Rows','Performed','']}>{r.items.map(v=><tr key={v.validation_run_id}>
          <td className="mono">{short(v.validation_run_id)}{v.validation_run_id===submission.latest_validation_run_id&&<small className="subline">Latest</small>}</td><td><Badge value={v.outcome??v.status}/></td><td>{fmt(v.row_count)}</td><td>{date(v.created_at)}</td><td><Button kind="ghost" onClick={()=>setSelected(v.validation_run_id)}>{selected===v.validation_run_id?'Viewing':'View report'}</Button></td>
        </tr>)}</Table>:<Empty title="No validation runs"/>}
        <Pager offset={list.offset} count={r.items.length} more={r.next_offset!==null} previous={list.previous} next={list.next}/>
      </>}</Result>
    </Section>
    {selected&&<ValidationReport key={selected} id={selected}>{r=><ComparisonWorkflow key={r.validation_run_id} submission={submission} validation={r} onDecision={onDecision}/>}</ValidationReport>}
  </>;
}
function ComparisonWorkflow({submission,validation,onDecision}:{submission:Submission;validation:Validation;onDecision:(d:Decision)=>void}){
  const {api,base,workspace}=useScope();
  const path=base+'/validations/'+validation.validation_run_id+'/comparisons';
  const list=usePage<ComparisonItem>(api,path);
  const history=useQuery<History>(api,base+'/datasets/'+submission.dataset_id+'/snapshots?limit=100');
  const [selected,setSelected]=useState<string|null>(null);
  const [mode,setMode]=useState<'head'|'snapshot'|'preview'>('head');
  const [snapshot,setSnapshot]=useState('');
  const [reference,setReference]=useState('');
  const action=useAction();
  const [job,setJob]=useState<Job|null>(null);
  const latest=submission.latest_validation_run_id===validation.validation_run_id;
  const final=['accepted','rejected'].includes(submission.status);
  const primary=selected||list.data?.items[0]?.comparison_id||null;
  return <>
    <Section title="Historical comparison" subtitle="Compare this validated feed against accepted data or an explicit preview.">
      {!latest&&<Notice tone="warning">Historical validation run. Only the latest run can be used for a final decision.</Notice>}
      {latest&&!final&&validation.outcome!=='block'&&can(workspace.role,'write')&&<form onSubmit={e=>{e.preventDefault();action.run(signal=>runJob(api,base,{kind:'compare',run_id:validation.validation_run_id,...(mode==='snapshot'?{snapshot_id:snapshot}:mode==='preview'?{reference_id:reference.trim()}: {})},signal,setJob),r=>{setSelected(resultId(r,'comparison_id'));list.first();});}}>
        <div className="form-grid"><Field label="Comparison baseline"><select value={mode} disabled={action.busy} onChange={e=>setMode(e.target.value as typeof mode)}><option value="head">Current accepted head / initial</option><option value="snapshot">Explicit accepted snapshot</option><option value="preview">Preview from earlier comparison</option></select></Field>
        {mode==='snapshot'&&<Result query={history}>{r=><Field label="Accepted snapshot"><select value={snapshot} required onChange={e=>setSnapshot(e.target.value)}><option value="">Choose snapshot</option>{r.snapshots.map(s=><option key={s.snapshot_id} value={s.snapshot_id}>v{s.version??'Legacy'} · {date(s.created_at)}</option>)}</select></Field>}</Result>}
        {mode==='preview'&&<Field label="Reference comparison ID" hint="Paste a comparison UUID from this dataset. Preview comparisons cannot be approved."><input value={reference} required onChange={e=>setReference(e.target.value)}/></Field>}</div>
        <div className="actions"><Button kind="primary" type="submit" disabled={action.busy||(mode==='snapshot'&&!snapshot)||(mode==='preview'&&!reference.trim())}>{action.busy?'Comparing…':'Run comparison'}</Button></div>
        <JobProgress job={job}/><ErrorBox error={action.error}/>
      </form>}
      {validation.outcome==='block'&&<Notice tone="warning">Resolve the blocking errors before comparing, or reject this validation.</Notice>}
      <Result query={list}>{r=><>
        {r.items.length?<Table label="Comparison runs" headers={['Comparison ID','Baseline','Projection','Created','']}>{r.items.map(c=><tr key={c.comparison_id}><td className="mono" title={c.comparison_id}>{short(c.comparison_id)}</td><td><Badge value={c.baseline_kind}/></td><td><Badge value={c.projection_outcome}/></td><td>{date(c.created_at)}</td><td><Button kind="ghost" onClick={()=>setSelected(c.comparison_id)}>{primary===c.comparison_id?'Viewing':'View changes'}</Button></td></tr>)}</Table>:<Empty title="No comparisons for this validation"/>}
        <Pager offset={list.offset} count={r.items.length} more={r.next_offset!==null} previous={list.previous} next={list.next}/>
      </>}</Result>
      {latest&&!final&&can(workspace.role,'review')&&list.data&&!primary&&<DecisionControl path={base+'/validations/'+validation.validation_run_id+'/reject'} decision="reject" warning={false} onDecision={onDecision}/>}
    </Section>
    {primary&&<ComparisonReport key={primary} id={primary} validation={validation} submission={submission} onDecision={onDecision}/>}
  </>;
}
