import { useState } from 'react';
import { paginated } from './api';
import { useAction, useQuery } from './hooks';
import { useScope } from './scope';
import { runJob, resultId, type Job } from './jobs-api';
import { JobProgress } from './jobs';
import { can, type Comparison, type Decision, type Finding, type Normalization, type Snapshot, type Submission, type Validation } from './types';
import { Badge, Bars, Button, Confirm, Details, Empty, ErrorBox, Field, Json, Metric, Notice, Pager, Result, Section, Table, date, fmt, label, short } from './ui';

function Findings({ findings, title = 'Findings' }: {findings:Finding[];title?:string}){
  return findings.length?<Table label={title} headers={['Severity','Source row','Field / rule','Finding']}>{findings.map((f,i)=><tr key={i}>
    <td><Badge value={f.severity}/></td><td>{f.source_row??'—'}</td><td>{f.field??'—'}{f.rule_id&&<small className="subline">{f.rule_id}</small>}</td>
    <td>{f.message}<small className="subline">{f.code}{f.conversion_code?' · '+f.conversion_code:''}</small></td>
  </tr>)}</Table>:<Empty title="No findings on this page"/>;
}
export function NormalizationReport({id}:{id:string}){
  const [values,setValues]=useState(false);
  return <Section title="Normalization" actions={<Field label="Show source values"><input type="checkbox" checked={values} onChange={e=>setValues(e.target.checked)}/></Field>}>
    <NormalizationPage key={id+String(values)} id={id} values={values}/>
  </Section>;
}
function NormalizationPage({id,values}:{id:string;values:boolean}){
  const {api,base}=useScope();
  const [offset,setOffset]=useState(0);
  const result=useQuery<Normalization>(api,paginated(base+'/submissions/'+id+'/report?include_values='+values,offset));
  return <Result query={result}>{r=><>
    <div className="metrics three"><Metric title="Data rows" value={r.rows}/><Metric title="Invalid rows" value={r.invalid_rows} tone={r.invalid_rows?'amber':''}/><Metric title="Conversion findings" value={r.issue_count}/></div>
    <div className="report-meta"><span>{r.format.toUpperCase()} {r.sheet?' · '+r.sheet:''}</span><span>{fmt(r.blank_rows)} blank rows</span>{r.unmapped_headers.length>0&&<span>Unmapped: {r.unmapped_headers.join(', ')}</span>}</div>
    {values?<><Notice>Large integers beyond JavaScript's safe range are shown as strings to preserve every digit.</Notice>
      {r.normalized_rows?.length?<Table label="Normalized records" headers={['Source row','Canonical values','Findings']}>{r.normalized_rows.map(row=><tr key={row.source_row}><td>{row.source_row}</td><td><Json value={row.data}/></td><td>{row.findings.length}</td></tr>)}</Table>:<Empty title="No rows on this page"/>}</>
      :r.findings.length?<Table label="Conversion findings" headers={['Source row','Field','Conversion issue']}>{r.findings.flatMap(row=>row.fields.map((f,i)=><tr key={row.source_row+'-'+i}><td>{row.source_row}</td><td>{f.field}</td><td>{label(f.code)}</td></tr>))}</Table>:<Empty title="No conversion findings" detail="Run business validation to check the contract's rules."/>}
    <Pager offset={offset} count={values?(r.normalized_rows?.length??0):r.findings.length} more={r.next_offset!==null} previous={()=>setOffset(n=>Math.max(0,n-20))} next={()=>setOffset(r.next_offset!)}/>
  </>}</Result>;
}
export function ValidationReport({id,children}:{id:string;children?:(report:Validation)=>React.ReactNode}){
  const {api,base}=useScope();
  const [offset,setOffset]=useState(0);
  const query=useQuery<Validation>(api,paginated(base+'/validations/'+id,offset));
  return <Result query={query}>{r=><>
    <Section title="Validation result" actions={<Badge value={r.outcome}/>}>
      <div className="metrics three"><Metric title="Errors" value={r.counts.error} tone={r.counts.error?'red':''}/><Metric title="Warnings" value={r.counts.warning} tone={r.counts.warning?'amber':''}/><Metric title="Information" value={r.counts.info}/></div>
      <div className="report-meta"><span>Contract v{r.contract_version}</span><span>{fmt(r.rows)} rows</span><span>{fmt(r.stored_issue_count)} retained findings</span></div>
      {!!r.omitted_issue_count&&<Notice tone="warning">{fmt(r.omitted_issue_count)} findings omitted by the retention limit. Severity totals include them.</Notice>}
      <Findings findings={r.findings}/>
      <Pager offset={offset} count={r.findings.length} more={r.next_offset!==null} previous={()=>setOffset(n=>Math.max(0,n-20))} next={()=>setOffset(r.next_offset!)}/>
    </Section>
    {children?.(r)}
  </>}</Result>;
}
export function ComparisonReport({id,submission,validation,onDecision}:{id:string;submission:Submission;validation:Validation;onDecision:(decision:Decision)=>void}){
  const [values,setValues]=useState(false);
  return <Section title="Comparison result" actions={<Field label="Show before / after values"><input type="checkbox" checked={values} onChange={e=>setValues(e.target.checked)}/></Field>}>
    <ComparisonPage key={id+String(values)} id={id} values={values} submission={submission} validation={validation} onDecision={onDecision}/>
  </Section>;
}
function ComparisonPage({id,values,submission,validation,onDecision}:{id:string;values:boolean;submission:Submission;validation:Validation;onDecision:(decision:Decision)=>void}){
  const {api,base,workspace}=useScope();
  const [offset,setOffset]=useState(0);
  const query=useQuery<Comparison>(api,paginated(base+'/comparisons/'+id+'?include_values='+values,offset));
  return <Result query={query}>{r=>{
    const colors={added:'#23856e',modified:'#d4a23e',removed:'#bd4e55',unchanged:'#8d9da6',carried:'#6489b9'};
    const changes=Object.entries(r.counts).map(([key,count])=>({name:label(key),count,color:colors[key as keyof typeof colors]}));
    const warnings=validation.outcome==='review'||r.projection.outcome==='review';
    const latest=submission.latest_validation_run_id===validation.validation_run_id;
    const final=['accepted','rejected'].includes(submission.status);
    const staleAtComparison=r.baseline_kind==='accepted'&&r.baseline_snapshot_id!==r.head_snapshot_id;
    const canApprove=!staleAtComparison&&latest&&!final&&r.baseline_kind!=='preview'&&r.projection.outcome!=='block'&&validation.outcome!=='block'&&can(workspace.role,'review');
    return <>
      <div className="report-meta"><Badge value={r.baseline_kind}/><span>{label(r.feed_mode)} feed</span><span>Projection <Badge value={r.projection.outcome}/></span></div>
      <div className="metrics three"><Metric title="Baseline rows" value={r.baseline_rows}/><Metric title="Incoming rows" value={r.incoming_rows}/><Metric title="Projected rows" value={r.projected_rows}/></div>
      <div className="overview-grid report-grid">
        <div><h3>Record changes</h3><Bars values={changes}/></div>
        <div><h3>Projected validation</h3><div className="metrics three mini"><Metric title="Errors" value={r.projection.counts.error}/><Metric title="Warnings" value={r.projection.counts.warning}/><Metric title="Info" value={r.projection.counts.info}/></div><p className="muted">The projected dataset is checked again before approval.</p></div>
      </div>
      {r.baseline_kind==='preview'&&<Notice tone="warning">Preview comparisons cannot be approved. Compare against the current accepted head to create an approvable proposal.</Notice>}
      {staleAtComparison&&<Notice tone="warning">This explicit baseline was not the accepted head when compared. Compare against the current head before approval.</Notice>}
      {!!r.omitted_change_count&&<Notice tone="warning">{fmt(r.omitted_change_count)} changes are omitted from retained details. Counts above include them.</Notice>}
      {r.changes.length?<Table label="Historical record changes" headers={['Change','Record ID','Changed fields','Before row','After row',...(values?['Before','After']:[])]}>{r.changes.map(c=><tr key={c.record_key}>
        <td><Badge value={c.kind}/></td><td className="mono" title={c.record_key}>{short(c.record_key)}</td><td>{c.changed_fields.join(', ')||'—'}</td><td>{c.before_source_row??'—'}</td><td>{c.after_source_row??'—'}</td>{values&&<><td><Json value={c.before_data??null}/></td><td><Json value={c.after_data??null}/></td></>}
      </tr>)}</Table>:<Empty title="No retained changes on this page"/>}
      {!!Object.keys(r.field_change_counts).length && <Details label="Changed field totals"><Json value={r.field_change_counts}/></Details>}
      {(r.projection.findings.length>0||r.projection.omitted_issue_count>0)&&<><h3 className="section-spaced">Projected findings</h3>{!!r.projection.omitted_issue_count&&<Notice tone="warning">{fmt(r.projection.omitted_issue_count)} projected findings omitted.</Notice>}<Findings title="Projected findings" findings={r.projection.findings}/></>}
      <Pager offset={offset} count={Math.max(r.changes.length,r.projection.findings.length)} more={r.next_offset!==null} previous={()=>setOffset(n=>Math.max(0,n-20))} next={()=>setOffset(r.next_offset!)}/>
      {canApprove&&<DecisionControl key={r.comparison_id} path={base+'/comparisons/'+r.comparison_id+'/approve'} comparisonId={r.comparison_id} decision="approve" warning={warnings} onDecision={onDecision}/>}
      {latest&&!final&&can(workspace.role,'review')&&<DecisionControl key={r.comparison_id+'reject'} path={base+'/comparisons/'+r.comparison_id+'/reject'} decision="reject" warning={false} onDecision={onDecision}/>}
    </>;
  }}</Result>;
}
export function DecisionControl({path,comparisonId,decision,warning,onDecision}:{path:string;comparisonId?:string;decision:'approve'|'reject';warning:boolean;onDecision:(d:Decision)=>void}){
  const {api,base}=useScope();
  const [job,setJob]=useState<Job|null>(null);
  const [open,setOpen]=useState(false);
  const [note,setNote]=useState('');
  const [ack,setAck]=useState(false);
  const action=useAction();
  const reject=decision==='reject';
  const noteRequired=reject||warning;
  return <div className="decision-control">
    {!open?<Button kind={reject?'danger':'primary'} onClick={()=>setOpen(true)}>{reject?'Reject submission':'Approve & publish snapshot'}</Button>:
      <Confirm title={reject?'Reject this submission?':'Approve this comparison?'} actionLabel={reject?'Confirm rejection':'Confirm approval'} busy={action.busy} danger={reject} cancel={()=>{setOpen(false);action.clear();}} confirm={()=>{
        if((noteRequired&&!note.trim())||(warning&&!ack)){action.setError('Provide the required note and acknowledge all warnings.');return;}
        action.run(async signal=>{
          if(reject)return api.json<Decision>(path,{method:'POST',signal,body:{note:note.trim()}});
          if(!comparisonId)throw new Error('Missing comparison ID');
          const result=await runJob(api,base,{kind:'approve',comparison_id:comparisonId,note:note.trim()||null,acknowledge_warnings:ack},signal,setJob);
          return api.get<Decision>(base+'/decisions/'+resultId(result,'decision_id'),signal);
        },d=>{setOpen(false);onDecision(d);});
      }}>
        <p>{reject?'This is a final decision and does not move the accepted head.':'The server will recheck the latest contract and accepted baseline, then atomically create the next immutable snapshot.'}</p>
        <Field label={noteRequired?'Decision note (required)':'Decision note (optional)'}><textarea rows={3} value={note} maxLength={2000} disabled={action.busy} onChange={e=>setNote(e.target.value)}/></Field>
        {warning&&<label className="checkline"><input type="checkbox" checked={ack} disabled={action.busy} onChange={e=>setAck(e.target.checked)}/>I have reviewed and acknowledge the warnings.</label>}
        <JobProgress job={job}/><ErrorBox error={action.error}/>
      </Confirm>}
  </div>;
}
export function DecisionDetails({id}:{id:string}){
  const {api,base}=useScope();
  const query=useQuery<Decision>(api,base+'/decisions/'+id);
  return <Result query={query}>{r=><div className="decision-detail"><Badge value={r.decision}/><dl className="facts">
    <dt>Reviewer</dt><dd className="break">{r.actor}</dd><dt>Decided at</dt><dd>{date(r.created_at)}</dd><dt>Note</dt><dd>{r.note||'—'}</dd>
    <dt>Warnings acknowledged</dt><dd>{r.warnings_acknowledged?'Yes':'No'}</dd><dt>Snapshot version</dt><dd>{r.snapshot_version??'—'}</dd></dl></div>}</Result>;
}
export function SnapshotDetails({id}:{id:string}){
  const {api,base}=useScope();
  const download=useAction();
  const [values,setValues]=useState(false);
  const [cursor,setCursor]=useState<string|null>(null);
  const [trail,setTrail]=useState<(string|null)[]>([]);
  const query=useQuery<Snapshot>(api,base+'/snapshots/'+id+'?limit=20&include_values='+values+(cursor?'&after_key='+encodeURIComponent(cursor):''));
  return <Result query={query}>{r=><>
    <div className="metrics two"><Metric title="Version" value={r.version??'Legacy'}/><Metric title="Accepted rows" value={r.row_count??0}/></div>
    <dl className="facts"><dt>Created</dt><dd>{date(r.created_at)}</dd><dt>Snapshot ID</dt><dd className="mono break">{r.snapshot_id}</dd><dt>State SHA-256</dt><dd className="mono break">{r.state_sha256??'Unavailable'}</dd><dt>Parent snapshot</dt><dd className="mono break">{r.parent_snapshot_id??'Initial snapshot'}</dd></dl>
    {r.legacy?<Notice tone="warning">This legacy snapshot has no verified materialization. Row values cannot be retrieved.</Notice>:<label className="checkline"><input type="checkbox" checked={values} onChange={e=>{setValues(e.target.checked);setCursor(null);setTrail([]);}}/>Show accepted row values</label>}
    {!r.legacy&&<><div className="actions"><Button disabled={download.busy} onClick={()=>download.run(signal=>api.download(base+'/snapshots/'+id+'/export?format=json','snapshot-v'+r.version+'.json',signal))}>Download exact JSON</Button><Button disabled={download.busy} onClick={()=>download.run(signal=>api.download(base+'/snapshots/'+id+'/export?format=csv','snapshot-v'+r.version+'.csv',signal))}>Download CSV</Button></div><Notice>JSON preserves exact values. CSV prefixes text cells with an apostrophe for spreadsheet use.</Notice><ErrorBox error={download.error}/></>}
    {values&&<><Notice>Large integers beyond JavaScript's safe range are shown as strings to preserve exact digits.</Notice>
      {r.records?.length?<Table label="Accepted records" headers={['Record key','Source submission','Source row','Data']}>{r.records.map(v=><tr key={v.record_key}><td className="mono" title={v.record_key}>{short(v.record_key)}</td><td className="mono" title={v.source_submission_id}>{short(v.source_submission_id)}</td><td>{v.source_row}</td><td><Json value={v.data}/></td></tr>)}</Table>:<Empty title="No records on this page"/>}
      <Pager offset={trail.length*20} count={r.records?.length??0} more={!!r.next_after_key} previous={()=>{setCursor(trail[trail.length-1]??null);setTrail(t=>t.slice(0,-1));}} next={()=>{if(r.next_after_key){setTrail(t=>[...t,cursor]);setCursor(r.next_after_key);}}}/>
    </>}
    <Details label="Approval evidence"><DecisionDetails id={r.decision_id}/></Details>
  </>}</Result>;
}
