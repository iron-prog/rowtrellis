import { useQuery } from './hooks';
import { useScope } from './scope';
import type { Overview as OverviewData, Status } from './types';
import { Badge, Bars, Button, Empty, Heading, Metric, Result, Section, Table, date, fmt } from './ui';

const states: { status: Status; name: string; color: string }[] = [
  {status:'accepted',name:'Accepted',color:'#23856e'},
  {status:'ready',name:'Ready',color:'#4f9a8b'},
  {status:'review',name:'Needs review',color:'#d4a23e'},
  {status:'blocked',name:'Blocked',color:'#bd4e55'},
  {status:'received',name:'Received',color:'#9daebc'},
  {status:'validating',name:'Validating',color:'#6489b9'},
  {status:'rejected',name:'Rejected',color:'#c27975'},
  {status:'failed',name:'Failed',color:'#835d83'},
];
export function Overview() {
  const { api, base, workspace, navigate } = useScope();
  const query = useQuery<OverviewData>(api, base + '/overview');
  const limits = useQuery<Record<'source_bytes'|'retained_rows'|'artifacts'|'jobs',{used:number;limit:number}>>(api, base + '/usage');
  return <>
    <Heading title="Workspace overview" description={`Monitor incoming supplier data and accepted versions across ${workspace.name}.`}>
      <Button onClick={()=>{query.reload();limits.reload();}}>Refresh</Button>
      <Button kind="primary" onClick={() => navigate({page:'datasets'})}>View datasets</Button>
    </Heading>
    <Result query={query}>{data => {
      const c = data.submission_counts;
      const pending = (c.ready ?? 0) + (c.review ?? 0);
      return <>
        {!data.snapshots&&<div className="getting-started-callout"><div><strong>Set up your first accepted dataset</strong><p>Follow the guided setup from contract to reviewed snapshot.</p></div><Button kind="primary" onClick={()=>navigate({page:'onboarding'})}>Open getting started</Button></div>}
        <div className="metrics four">
          <Metric title="Datasets" value={data.datasets} detail={`${fmt(data.suppliers)} suppliers`} />
          <Metric title="Submissions" value={data.submissions} detail="All incoming feeds" />
          <Metric title="Awaiting review" value={pending} detail={`${fmt(c.blocked ?? 0)} blocked by validation`} tone="amber" />
          <Metric title="Accepted snapshots" value={data.snapshots} detail="Versioned history" tone="green" />
        </div>
        <div className="overview-grid">
          <Section title="Submission status" subtitle="Current status across this workspace">
            {data.submissions ? <Bars values={states.map(s => ({name:s.name,count:c[s.status] ?? 0,color:s.color}))} /> : <Empty title="No submissions yet" detail="Upload a supplier file to start tracking its status." />}
          </Section>
          <Section title="Review workload" subtitle="What requires attention">
            <div className="workload"><strong>{fmt(pending)}</strong><span>Ready for a decision</span></div>
            <div className="workload-secondary"><span>Blocked submissions</span><strong>{fmt(c.blocked ?? 0)}</strong></div>
            <div className="workload-secondary"><span>Awaiting validation</span><strong>{fmt((c.received ?? 0) + (c.validating ?? 0))}</strong></div>
            <div className="panel-foot"><Button onClick={() => navigate({page:'review'})}>Open review queue</Button></div>
          </Section>
        </div>
        <Section title="Workspace usage" subtitle="Logical limits for retained data and processing history">
          <Result query={limits}>{items=><div className="metrics two">
            {([['source_bytes','Original files'],['retained_rows','Retained rows and findings'],['artifacts','Data artifacts'],['jobs','Job history']] as const).map(([key,name])=>{
              const item=items[key];
              return <Metric key={key} title={name} value={key==='source_bytes'? `${(item.used/1048576).toFixed(1)} MiB`:fmt(item.used)}
                detail={key==='source_bytes'? `Limit: ${(item.limit/1048576).toFixed(0)} MiB`:`Limit: ${fmt(item.limit)}`}
                tone={item.used>=item.limit?'amber':undefined}/>;
            })}
          </div>}</Result>
        </Section>
        <Section title="Recent submissions" subtitle="Latest 10 uploads across the workspace">
          {data.recent.length ? <Table label="Recent submissions" headers={['File / dataset','Feed','Status','Received','']}>
            {data.recent.map(r => <tr key={r.submission_id}><td><button className="link strong" onClick={() => navigate({page:'submission',datasetId:r.dataset_id,submissionId:r.submission_id})}>{r.original_name}</button><small className="subline">{r.dataset_name}</small></td>
              <td>{r.feed_mode}</td><td><Badge value={r.status}/></td><td>{date(r.created_at)}</td><td><Button kind="ghost" onClick={() => navigate({page:'submission',datasetId:r.dataset_id,submissionId:r.submission_id})}>Open</Button></td></tr>)}
          </Table> : <Empty title="No data received" detail="Create a dataset and upload your first file." action={<Button kind="primary" onClick={() => navigate({page:'datasets'})}>Go to datasets</Button>} />}
        </Section>
      </>;
    }}</Result>
  </>;
}
