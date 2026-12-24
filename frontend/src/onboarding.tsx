import { useState } from 'react';
import { useAction, usePage, useQuery } from './hooks';
import { useScope } from './scope';
import { can, type Dataset, type Route, type Role, type Status } from './types';
import { Badge, Button, Empty, ErrorBox, Field, Heading, Notice, Pager, Result, Section } from './ui';

export type Progress = {
  dataset: {dataset_id:string;name:string;supplier_name:string}|null;
  contract_published:boolean; submission:{submission_id:string;status:Status}|null;
  validation_completed:boolean;comparison_completed:boolean;accepted_snapshot_id:string|null;
};
type Step = {name:string; description:string; complete:boolean; route:Route; allowed:boolean};
export function setupSteps(p:Progress,role:Role):Step[] {
  const d=p.dataset?.dataset_id;
  const ds=(tab:'contracts'|'submissions'|'review'|'snapshots'):Route=>d?{page:'dataset',datasetId:d,tab}:{page:'datasets'};
  const sub:Route=d&&p.submission?{page:'submission',datasetId:d,submissionId:p.submission.submission_id}:ds('submissions');
  return [
    {name:'Create a dataset',description:'Choose a supplier and organize the feed.',complete:!!d,route:{page:'datasets'},allowed:can(role,'manage')},
    {name:'Publish a contract',description:'Define required fields, identity keys and business rules.',complete:p.contract_published,route:ds('contracts'),allowed:can(role,'manage')},
    {name:'Upload a full file',description:'Inspect the CSV or XLSX and map its columns.',complete:!!p.submission,route:ds('submissions'),allowed:can(role,'write')},
    {name:'Run validation',description:'Check the selected file against the contract; correct blocking findings.',complete:p.validation_completed,route:sub,allowed:can(role,'write')},
    {name:'Compare changes',description:'Create the projected baseline or compare against the accepted head.',complete:p.comparison_completed,route:sub,allowed:can(role,'write')},
    {name:'Accept the first snapshot',description:'An authorized reviewer explicitly approves eligible evidence.',complete:!!p.accepted_snapshot_id,route:ds('review'),allowed:can(role,'review')},
  ];
}
export const slugFor=(name:string)=>name.toLowerCase().trim().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'').slice(0,100);
function SetupForm({created}:{created:(id:string)=>void}) {
  const {api,base}=useScope();
  const [supplier,setSupplier]=useState('');
  const [name,setName]=useState('');
  const [slug,setSlug]=useState('');
  const [edited,setEdited]=useState(false);
  const [template,setTemplate]=useState<'custom'|'inventory'>('custom');
  const action=useAction();
  return <Section title="Create a dataset" subtitle="Create the supplier and dataset together. An exact existing supplier name in this workspace will be reused.">
    <form onSubmit={e=>{e.preventDefault();action.run(signal=>api.json<{dataset_id:string}>(base+'/onboarding/datasets',{
      method:'POST',signal,body:{supplier_name:supplier.trim(),name:name.trim(),slug,template}
    }),d=>created(d.dataset_id));}}>
      <div className="form-grid">
        <Field label="Supplier name"><input required maxLength={160} value={supplier} onChange={e=>setSupplier(e.target.value)} disabled={action.busy} placeholder="e.g. North Distribution"/></Field>
        <Field label="Dataset name"><input required maxLength={160} value={name} onChange={e=>{setName(e.target.value);if(!edited)setSlug(slugFor(e.target.value));}} disabled={action.busy} placeholder="e.g. Supplier inventory"/></Field>
        <Field label="Dataset slug"><input required maxLength={100} pattern="[a-z0-9][a-z0-9_\-]{0,99}" value={slug} onChange={e=>{setEdited(true);setSlug(e.target.value);}} disabled={action.busy}/></Field>
        <Field label="Starting contract"><select value={template} onChange={e=>setTemplate(e.target.value as 'custom'|'inventory')} disabled={action.busy}><option value="custom">Custom — publish my own contract</option><option value="inventory">Inventory starter — publish example rules</option></select></Field>
      </div>
      {template==='inventory'&&<Notice>Publishes example inventory rules: SKU keys, decimal price, stock quantity and update date. Review and adjust the contract to fit your data before accepting real submissions. No sample data is uploaded automatically.</Notice>}
      <ErrorBox error={action.error}/><Button kind="primary" type="submit" disabled={action.busy||!supplier.trim()||!name.trim()||!/^[a-z0-9][a-z0-9_-]{0,99}$/.test(slug)}>{action.busy?'Creating…':'Create dataset and continue'}</Button>
    </form>
  </Section>;
}
export function Onboarding({initialDatasetId}:{initialDatasetId?:string}) {
  const {api,base,workspace,navigate}=useScope();
  const [selected,setSelected]=useState(initialDatasetId??'');
  const [show,setShow]=useState(false);
  const datasets=usePage<Dataset>(api,base+'/datasets',20);
  const query=useQuery<Progress>(api,base+'/onboarding'+(selected?'?dataset_id='+encodeURIComponent(selected):''));
  const choose=(id:string)=>{setSelected(id);setShow(false);};
  return <>
    <Heading title="Getting started" description="Set up a dataset, validate its first feed and accept a trusted baseline.">
      <Button onClick={()=>{query.reload();datasets.reload();}}>Refresh progress</Button>
    </Heading>
    <Result query={datasets}>{page=><>
      {page.items.length>0&&<Section title="Dataset to set up" actions={can(workspace.role,'manage')?<Button onClick={()=>setShow(!show)}>{show?'Close form':'+ New dataset'}</Button>:undefined}>
        <Field label="Setup dataset"><select value={selected||query.data?.dataset?.dataset_id||''} onChange={e=>choose(e.target.value)}>
          <option value="">Default dataset</option>
          {(selected||query.data?.dataset?.dataset_id)&&!page.items.some(d=>d.dataset_id===(selected||query.data?.dataset?.dataset_id))&&<option value={selected||query.data?.dataset?.dataset_id}>Current dataset</option>}
          {page.items.map(d=><option value={d.dataset_id} key={d.dataset_id}>{d.name} ({d.slug})</option>)}
        </select></Field>
        <Pager offset={datasets.offset} count={page.items.length} more={page.next_offset!==null} previous={datasets.previous} next={datasets.next}/>
      </Section>}
      {(show||page.items.length===0&&can(workspace.role,'manage'))&&<SetupForm created={id=>{choose(id);datasets.first();query.reload();}}/>}
    </>}</Result>
    <Result query={query}>{p=>{
      const steps=setupSteps(p,workspace.role);
      const complete=steps.filter(s=>s.complete).length;
      const next=steps.find(s=>!s.complete);
      return <>
        <Section title={p.dataset?p.dataset.name:'Your first dataset'} subtitle={p.dataset?'Supplier: '+p.dataset.supplier_name:'Awaiting dataset setup'}>
          <div className="setup-progress"><strong>{complete} of {steps.length} milestones complete</strong><progress aria-label="Onboarding progress" value={complete} max={steps.length}/></div>
          {p.accepted_snapshot_id?<Notice tone="success">First accepted baseline is available. Continue uploading subsequent full or delta feeds.</Notice>:p.submission?<p>Tracked submission: <Badge value={p.submission.status}/></p>:null}
          {!p.accepted_snapshot_id&&p.submission&&['blocked','rejected','failed'].includes(p.submission.status)&&<Notice tone="warning">This file cannot establish an accepted baseline in its current state. Review the findings and submit a corrected full file. {can(workspace.role,'write')&&p.dataset&&<Button onClick={()=>navigate({page:'dataset',datasetId:p.dataset!.dataset_id,tab:'submissions'})}>Open submissions</Button>}</Notice>}
          {!p.dataset&&!can(workspace.role,'manage')&&<Empty title="Waiting for an administrator" detail="Ask an administrator to create the dataset and publish its contract."/>}
          <ol className="setup-steps">{steps.map((s,i)=><li key={s.name} className={s.complete?'complete':s===next?'current':''}>
            <span aria-hidden="true" className="step-indicator">{s.complete?'✓':i+1}</span>
            <div><strong>{s.name}</strong><p>{s.description}</p>{!s.complete&&!s.allowed&&<small className="muted">Requires an authorized workspace member.</small>}</div>
            {p.dataset&&s.complete?<Button kind="ghost" onClick={()=>navigate(s.route)}>View</Button>:s===next&&s.allowed&&p.dataset?<Button kind="primary" onClick={()=>navigate(s.route)}>Continue</Button>:null}
          </li>)}</ol>
        </Section>
        {p.accepted_snapshot_id&&p.dataset&&<Section title="Next steps"><div className="actions"><Button kind="primary" onClick={()=>navigate({page:'dataset',datasetId:p.dataset!.dataset_id,tab:'snapshots'})}>View accepted history</Button><Button onClick={()=>navigate({page:'dataset',datasetId:p.dataset!.dataset_id,tab:'submissions'})}>Upload next feed</Button>{can(workspace.role,'manage')&&<Button onClick={()=>navigate({page:'members'})}>Invite teammates</Button>}</div></Section>}
      </>;
    }}</Result>
    <Section title="Practice with synthetic inventory" subtitle="Optional files for testing the inventory starter in a separate demo dataset. They contain no customer data.">
      <div className="starter-downloads"><a className="button" href="/starter/inventory-baseline.csv" download>Download example CSV</a><a className="button" href="/starter/inventory-mapping.json" download>Download column mapping</a><a className="button" href="/starter/inventory-contract.json" download>Download contract JSON</a></div>
      <p className="muted">Upload the CSV as a full feed, inspect its columns, import the mapping, stage the file, run validation, compare and have a reviewer approve. No approval happens automatically.</p>
    </Section>
  </>;
}
