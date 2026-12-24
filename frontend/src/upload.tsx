import { useState } from 'react';
import { useAction } from './hooks';
import { useScope } from './scope';
import { runJob, resultId, type Job } from './jobs-api';
import { JobProgress } from './jobs';
import { contractFields, draftColumns, encodeFile, fileError, importMapping, MAX_JSON, toMapping, type DraftColumn } from './mapping';
import { kinds, type Feed, type Preview, type ContractDetail, type ContractVersion, type Page } from './types';
import { Button, ErrorBox, Field, fmt, Notice, Section, Table } from './ui';

export function UploadForm({ datasetId, close, uploaded }: { datasetId:string; close:()=>void; uploaded:(id:string)=>void }) {
  const {api,base}=useScope();
  const [file,setFile]=useState<File|null>(null);
  const [feed,setFeed]=useState<Feed>('full');
  const [preview,setPreview]=useState<Preview|null>(null);
  const [draft,setDraft]=useState<DraftColumn[]>([]);
  const [sheet,setSheet]=useState('');
  const [contract,setContract]=useState<ContractDetail|null>(null);
  const [fileIssue,setFileIssue]=useState<string|null>(null);
  const action=useAction();
  const [job,setJob]=useState<Job|null>(null);
  const path=base+'/datasets/'+datasetId;
  const choose=(f:File|null)=>{
    setFile(f);setPreview(null);setDraft([]);setSheet('');setContract(null);
    setFileIssue(f?fileError(f):null);action.clear();
  };
  const inspect=()=>{
    if(!file)return;
    action.run(async signal=>{
      const file_base64=await encodeFile(file);
      if(signal.aborted)throw new DOMException('Cancelled','AbortError');
      const parsed=await api.json<Preview>(path+'/preview',{method:'POST',signal,body:{filename:file.name,file_base64,sheet:sheet||null}});
      const versions=await api.get<Page<ContractVersion>>(path+'/contracts?limit=1',signal);
      const latest=versions.items[0];
      const detail=latest?await api.get<ContractDetail>(base+'/contracts/'+latest.contract_id,signal):null;
      return {parsed,detail};
    },({parsed,detail})=>{
      setPreview(parsed);setContract(detail);setSheet(parsed.sheet??'');
      setDraft(draftColumns(parsed.headers,contractFields(detail?.rules)));
    });
  };
  const change=(index:number,next:Partial<DraftColumn>)=>setDraft(old=>old.map((c,i)=>i===index?{...c,...next}:c));
  const fields=contractFields(contract?.rules);
  const included=draft.filter(c=>c.included);
  const missing=fields.filter(f=>!included.some(c=>c.target===f.name&&c.kind===f.kind)&&f.required!==false);
  const submit=()=>{
    if(!file||!preview?.headers.length)return;
    action.run(async signal=>{
      const mapping=toMapping(draft,preview.sheet);
      const file_base64=await encodeFile(file);
      if(signal.aborted)throw new DOMException('Cancelled','AbortError');
      return runJob(api,base,{kind:'ingest',dataset_id:datasetId,filename:file.name,feed_mode:feed,mapping,file_base64},signal,setJob);
    },r=>uploaded(resultId(r,'submission_id')));
  };
  return <Section title="Upload supplier data" subtitle="Inspect the source, map fields and create a staged submission." actions={<Button onClick={close} disabled={action.busy}>Cancel</Button>}>
    <form onSubmit={e=>{e.preventDefault();preview?.headers.length?submit():inspect();}}>
      <div className="form-grid">
        <Field label="Supplier file" hint="CSV or XLSX · maximum 10 MiB"><input type="file" accept=".csv,.xlsx" disabled={action.busy} onChange={e=>choose(e.target.files?.[0]??null)} required/></Field>
        <Field label="Feed mode" hint={feed==='full'?'Full feed replaces the accepted dataset; absent records may be removed.':'Delta feed updates or adds records while carrying forward existing rows.'}>
          <select value={feed} disabled={action.busy} onChange={e=>setFeed(e.target.value as Feed)}><option value="full">Full replacement</option><option value="delta">Delta update</option></select>
        </Field>
      </div>
      <ErrorBox error={fileIssue}/>
      {preview?.sheets.length ? <Field label="Worksheet"><select value={sheet} disabled={action.busy} onChange={e=>{setSheet(e.target.value);setPreview(p=>p?{...p,headers:[],rows:null}:null);setDraft([]);}}><option value="">Choose worksheet</option>{preview.sheets.map(s=><option key={s}>{s}</option>)}</select></Field>:null}
      {(!preview?.headers.length) && <Button kind="primary" type="submit" disabled={!file||!!fileIssue||action.busy||(!!preview?.sheets.length&&!sheet)}>{action.busy?'Inspecting file…':'Inspect file'}</Button>}
      {!!preview?.headers.length && <>
        <div className="mapping-summary"><strong>{fmt(preview.rows)} data rows · {fmt(preview.headers.length)} columns</strong><span>{fmt(preview.blank_rows)} blank rows · {preview.sheet??'CSV'}</span></div>
        <div className="mapping-toolbar"><div><h3>Column mapping</h3><p>{contract ? 'Suggested against contract v'+contract.version+'. Select required fields and adjust types.' : 'Select columns and define their canonical field names and types.'}</p></div>
          <Field label="Import mapping JSON"><input type="file" accept=".json,application/json" disabled={action.busy} onChange={e=>{
            const mappingFile=e.target.files?.[0];e.target.value='';if(!mappingFile)return;
            action.run(async()=>{if(mappingFile.size>MAX_JSON)throw new Error('Mapping JSON exceeds 256 KiB.');return importMapping(await mappingFile.text(),preview.headers,preview.sheet);},setDraft);
          }}/></Field></div>
        <datalist id="contract-fields">{fields.map(f=><option key={f.name} value={f.name}/>)}</datalist>
        <fieldset disabled={action.busy} className="unbordered"><Table label="Column mapping" headers={['Include','Source column','Target field','Type','Nullable']}>
          {draft.map((c,i)=><tr key={c.source}>
            <td><input aria-label={'Include '+c.source} type="checkbox" checked={c.included} onChange={e=>change(i,{included:e.target.checked})}/></td>
            <td>{c.source}</td><td><input aria-label={'Target '+c.source} list="contract-fields" value={c.target} disabled={!c.included} onChange={e=>{const f=fields.find(x=>x.name===e.target.value);change(i,{target:e.target.value,...(f?{kind:f.kind,nullable:f.required===false}:{})});}}/></td>
            <td><select aria-label={'Type '+c.source} value={c.kind} disabled={!c.included} onChange={e=>change(i,{kind:e.target.value as DraftColumn['kind']})}>{kinds.map(k=><option key={k}>{k}</option>)}</select></td>
            <td><input aria-label={'Nullable '+c.source} type="checkbox" checked={c.nullable} disabled={!c.included} onChange={e=>change(i,{nullable:e.target.checked})}/></td>
          </tr>)}
        </Table></fieldset>
        {missing.length>0&&<Notice tone="warning">Contract fields not mapped with the expected type: {missing.map(f=>f.name).join(', ')}. Validation will enforce the actual contract.</Notice>}
        <div className="actions mapping-footer"><span className="muted">{included.length} columns selected</span><Button onClick={inspect} disabled={action.busy}>Inspect again</Button><Button type="submit" kind="primary" disabled={action.busy||!included.length}>{action.busy?'Uploading…':'Upload & stage'}</Button></div>
      </>}
      <JobProgress job={job}/><ErrorBox error={action.error}/>
    </form>
  </Section>;
}
