import { useState } from 'react';
import { paginated } from './api';
import { useAction, usePage, useQuery } from './hooks';
import { useScope } from './scope';
import { can, type Dataset, type Page, type Supplier, type Tab } from './types';
import { Button, Empty, ErrorBox, Field, Heading, Loading, Notice, Pager, Result, Section, Table, date } from './ui';

export function Suppliers() {
  const { api, workspace, base, navigate } = useScope();
  const list = usePage<Supplier>(api, base + '/suppliers');
  const [name, setName] = useState('');
  const [show, setShow] = useState(false);
  const action = useAction();
  const [success, setSuccess] = useState(false);
  return <>
    <Heading title="Suppliers" description="Manage the organizations that send your data.">
      {can(workspace.role, 'manage') && <Button kind="primary" onClick={() => { setShow(!show); setSuccess(false); }}> {show ? 'Close form' : '+ New supplier'}</Button>}
    </Heading>
    {success && <Notice tone="success">Supplier created.</Notice>}
    {show && <Section title="Create supplier"><form onSubmit={e => { e.preventDefault(); action.run(signal => api.json(base + '/suppliers', {method:'POST',body:{name:name.trim()},signal}), () => {setName('');setShow(false);setSuccess(true);list.first();}); }}>
      <Field label="Supplier name"><input value={name} onChange={e=>setName(e.target.value)} required maxLength={160} autoComplete="off" placeholder="e.g. Acme Distribution"/></Field>
      <ErrorBox error={action.error}/><div className="actions"><Button kind="primary" type="submit" disabled={action.busy || !name.trim()}>{action.busy?'Creating…':'Create supplier'}</Button></div>
    </form></Section>}
    <Section title="Supplier directory" actions={<Button onClick={list.reload}>Refresh</Button>}>
      <Result query={list}>{data => <>
        {data.items.length ? <Table label="Suppliers" headers={['Supplier','Created','']}>{data.items.map(s=><tr key={s.supplier_id}><td><strong>{s.name}</strong></td><td>{date(s.created_at)}</td><td><Button kind="ghost" onClick={()=>navigate({page:'datasets',supplierId:s.supplier_id})}>View datasets</Button></td></tr>)}</Table>
          : <Empty title="No suppliers yet" detail={can(workspace.role,'manage')?'Create a supplier to organize its datasets.':'An administrator can create suppliers.'}/>}
        <Pager offset={list.offset} count={data.items.length} more={data.next_offset !== null} previous={list.previous} next={list.next}/>
      </>}</Result>
    </Section>
  </>;
}
export function SupplierPicker({ value, change }: { value: string; change: (id: string) => void }) {
  const {api,base} = useScope();
  const [offset,setOffset] = useState(0);
  const query = useQuery<Page<Supplier>>(api,paginated(base+'/suppliers',offset,100));
  const selected = query.data?.items.find(x=>x.supplier_id === value);
  return <>
    {query.loading ? <Loading/> : <ErrorBox error={query.error} retry={query.reload}/>}
    <Field label="Supplier"><select value={value} onChange={e=>change(e.target.value)} required disabled={query.loading || !!query.error}>
      <option value="">Choose supplier</option>
      {value && !selected && <option value={value}>Previously selected supplier</option>}
      {query.data?.items.map(s=><option key={s.supplier_id} value={s.supplier_id}>{s.name}</option>)}
    </select></Field>
    {query.data && (offset>0 || query.data.next_offset !== null) && <Pager offset={offset} count={query.data.items.length} more={query.data.next_offset!==null} previous={()=>setOffset(n=>Math.max(0,n-100))} next={()=>setOffset(query.data!.next_offset!)}/>}
  </>;
}
export function Datasets({ tab = 'submissions', initialSupplier = '' }: { tab?: Tab; initialSupplier?: string }) {
  const {api,workspace,base,navigate} = useScope();
  const [selectedSupplier,setSelectedSupplier] = useState(initialSupplier);
  return <>
    <Heading title={tab === 'review' ? 'Review queue' : tab==='snapshots' ? 'Snapshot history' : 'Datasets'} description={tab==='submissions'?'Organize supplier files, contracts and versioned data.':'Choose a dataset to continue.'}>
      {tab==='submissions' && can(workspace.role,'manage') && <Button onClick={()=>navigate({page:'suppliers'})}>Manage suppliers</Button>}
    </Heading>
    {tab === 'submissions' && <div className="filter panel compact"><SupplierPicker value={selectedSupplier} change={setSelectedSupplier}/><Button onClick={()=>setSelectedSupplier('')}>All suppliers</Button></div>}
    <DatasetList key={selectedSupplier + tab} supplier={selectedSupplier} tab={tab}/>
  </>;
}
function DatasetList({supplier,tab}:{supplier:string;tab:Tab}){
  const {api,workspace,base,navigate}=useScope();
  const list = usePage<Dataset>(api,base+'/datasets'+(supplier?'?supplier_id='+encodeURIComponent(supplier):''));
  const [create,setCreate]=useState(false);
  const [supplierId,setSupplierId]=useState(supplier);
  const [name,setName]=useState('');
  const [slug,setSlug]=useState('');
  const [slugEdited,setSlugEdited]=useState(false);
  const action=useAction();
  const go=(d:Dataset)=>navigate({page:'dataset',datasetId:d.dataset_id,tab});
  return <>
    {tab==='submissions' && can(workspace.role,'manage') && <div className="right"><Button kind="primary" onClick={()=>setCreate(!create)}>{create?'Close form':'+ New dataset'}</Button></div>}
    {create && <Section title="Create dataset"><form onSubmit={e=>{e.preventDefault(); action.run(signal=>api.json<Dataset>(base+'/datasets',{method:'POST',signal,body:{supplier_id:supplierId,name:name.trim(),slug}}),go);}}>
      <SupplierPicker value={supplierId} change={setSupplierId}/>
      <div className="form-grid"><Field label="Dataset name"><input value={name} required maxLength={160} onChange={e=>{setName(e.target.value);if(!slugEdited)setSlug(e.target.value.toLowerCase().trim().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'').slice(0,100));}} placeholder="Inventory"/></Field>
      <Field label="Dataset slug" hint="Lowercase letters, numbers, hyphens and underscores."><input required value={slug} pattern="[a-z0-9][a-z0-9_\-]{0,99}" onChange={e=>{setSlugEdited(true);setSlug(e.target.value);}} maxLength={100} /></Field></div>
      <ErrorBox error={action.error}/><Button kind="primary" type="submit" disabled={action.busy||!supplierId||!name.trim()||!/^[a-z0-9][a-z0-9_-]{0,99}$/.test(slug)}>{action.busy?'Creating…':'Create dataset'}</Button>
    </form></Section>}
    <Section title={tab==='submissions'?'Dataset directory':'Select dataset'} actions={<Button onClick={list.reload}>Refresh</Button>}>
      <Result query={list}>{data=><>
        {data.items.length ? <Table label="Datasets" headers={['Dataset','Slug','Created','']}>{data.items.map(d=><tr key={d.dataset_id}>
          <td><button className="link strong" onClick={()=>go(d)}>{d.name}</button></td><td className="muted">{d.slug}</td><td>{date(d.created_at)}</td><td><Button kind="ghost" onClick={()=>go(d)}>Open →</Button></td>
        </tr>)}</Table>:<Empty title="No datasets found" detail="Choose a different supplier or create a dataset."/>}
        <Pager offset={list.offset} count={data.items.length} more={data.next_offset!==null} previous={list.previous} next={list.next}/>
      </>}</Result>
    </Section>
  </>;
}
