import { useState } from 'react';
import { useAction, usePage } from './hooks';
import { useScope } from './scope';
import { Invitations } from './enrollment';
import type { Audit, Member, Role } from './types';
import { Badge, Button, Confirm, Details, Empty, ErrorBox, Field, Heading, Json, Notice, Pager, Result, Section, Table, date, label } from './ui';

export function Members(){
  const {api,base,account,refreshWorkspace}=useScope();
  const q=usePage<Member>(api,base+'/members');
  const [target,setTarget]=useState('');const [role,setRole]=useState<Role>('viewer');
  const [remove,setRemove]=useState<Member|null>(null);const [notice,setNotice]=useState(false);
  const action=useAction();
  const valid=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(target.trim());
  return <>
    <Heading title="Workspace members" description="Invite new teammates and manage existing role assignments."/>
    <Invitations/>
    {notice&&<Notice tone="success">Workspace membership updated.</Notice>}
    <Section title="Grant or update access" subtitle="Use an account UUID provided by your trusted installation operator.">
      <form onSubmit={e=>{e.preventDefault();action.run(signal=>api.json(base+'/members/'+encodeURIComponent(target.trim()),{method:'PUT',signal,body:{role}}),()=>{setNotice(true);q.first();if(target.trim()===account.account_id)refreshWorkspace();setTarget('');});}}>
        <div className="form-grid"><Field label="Account UUID"><input required value={target} onChange={e=>setTarget(e.target.value)} placeholder="Account UUID" /></Field>
        <Field label="Workspace role"><select value={role} onChange={e=>setRole(e.target.value as Role)}>{(['viewer','contributor','reviewer','admin'] as Role[]).map(r=><option key={r} value={r}>{label(r)}</option>)}</select></Field></div>
        <ErrorBox error={action.error}/><Button kind="primary" type="submit" disabled={!valid||action.busy}>{action.busy?'Saving…':'Save membership'}</Button>
      </form>
    </Section>
    <Section title="Current members" actions={<Button onClick={q.reload}>Refresh</Button>}>
      <Result query={q}>{r=><>
        {r.items.length?<Table label="Workspace members" headers={['Account','Role','Status','']}>{r.items.map(m=><tr key={m.account_id}>
          <td><strong>{m.display_name}{m.account_id===account.account_id?' (you)':''}</strong><small className="subline">{m.username}</small><small className="subline mono break">{m.account_id}</small></td><td><Badge value={m.role}/></td><td><Badge value={m.active?'active':'inactive'}/></td>
          <td><div className="actions"><Button kind="ghost" disabled={action.busy} onClick={()=>{setTarget(m.account_id);setRole(m.role);setNotice(false);}}>Edit</Button><Button kind="danger" disabled={action.busy} onClick={()=>{setRemove(m);setNotice(false);action.clear();}}>Remove</Button></div></td>
        </tr>)}</Table>:<Empty title="No members found"/>}
        <Pager offset={q.offset} count={r.items.length} more={r.next_offset!==null} previous={q.previous} next={q.next}/>
      </>}</Result>
      {remove&&<Confirm title={'Remove '+remove.display_name+'?'} danger busy={action.busy} actionLabel="Remove access" cancel={()=>setRemove(null)} confirm={()=>action.run(signal=>api.json(base+'/members/'+remove.account_id,{method:'DELETE',signal}),()=>{setRemove(null);setNotice(true);q.first();if(remove.account_id===account.account_id)refreshWorkspace();})}>
        <p>This account will lose access to this workspace. The last active administrator cannot be removed.</p><ErrorBox error={action.error}/>
      </Confirm>}
    </Section>
  </>;
}
export function AuditLog(){
  const {api,base}=useScope();const q=usePage<Audit>(api,base+'/audit');
  return <>
    <Heading title="Audit log" description="Trace server-attributed workspace activity and decisions."/>
    <Section title="Activity" actions={<Button onClick={q.reload}>Refresh</Button>}>
      <Result query={q}>{r=><>
        {r.items.length?<Table label="Audit events" headers={['Action','Actor','Resource','Date','Details']}>{r.items.map(event=><tr key={event.event_id}><td><strong>{label(event.action)}</strong></td><td className="break">{event.actor}</td><td>{label(event.entity_type)}<small className="subline mono break">{event.entity_id??'—'}</small></td><td>{date(event.created_at)}</td><td><Details label="View"><Json value={event.details}/></Details></td></tr>)}</Table>:<Empty title="No audit events"/>}
        <Pager offset={q.offset} count={r.items.length} more={r.next_offset!==null} previous={q.previous} next={q.next}/>
      </>}</Result>
    </Section>
  </>;
}
export function AccountSettings({signedOut}:{signedOut:(reason:string)=>void}){
  const {api,account}=useScope();
  const [old,setOld]=useState('');const [password,setPassword]=useState('');const [repeat,setRepeat]=useState('');
  const [show,setShow]=useState(false);const action=useAction();
  return <>
    <Heading title="Account security" description="Manage your local RowTrellis identity and sessions."/>
    <Section title="Your account"><dl className="facts"><dt>Display name</dt><dd>{account.display_name}</dd><dt>Username</dt><dd>{account.username}</dd><dt>Account UUID</dt><dd className="mono break">{account.account_id}</dd></dl></Section>
    <Section title="Change password" subtitle="A successful password change revokes every session, including this one.">
      <form onSubmit={e=>{e.preventDefault();if(password!==repeat){action.setError('The new passwords do not match.');return;}action.run(signal=>api.json('/auth/password',{method:'POST',signal,body:{old_password:old,new_password:password}}),()=>signedOut('Password changed. Sign in again.'));}}>
        <Field label="Current password"><input type="password" autoComplete="current-password" required maxLength={128} value={old} onChange={e=>setOld(e.target.value)}/></Field>
        <Field label="New password" hint="15–128 characters"><input type="password" autoComplete="new-password" required minLength={15} maxLength={128} value={password} onChange={e=>setPassword(e.target.value)}/></Field>
        <Field label="Confirm new password"><input type="password" autoComplete="new-password" required minLength={15} maxLength={128} value={repeat} onChange={e=>setRepeat(e.target.value)}/></Field>
        <ErrorBox error={action.error}/><Button kind="primary" type="submit" disabled={action.busy}>{action.busy?'Changing…':'Change password'}</Button>
      </form>
    </Section>
    <Section title="Sign out everywhere" subtitle="Revoke every active session for your account.">
      {show?<Confirm title="Revoke all sessions?" danger busy={action.busy} cancel={()=>setShow(false)} actionLabel="Sign out everywhere" confirm={()=>action.run(signal=>api.json('/auth/logout-all',{method:'POST',signal}),()=>signedOut('All sessions revoked.'))}><ErrorBox error={action.error}/></Confirm>:<Button kind="danger" onClick={()=>setShow(true)}>Sign out everywhere</Button>}
    </Section>
  </>;
}
