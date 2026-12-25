import { useState } from 'react';
import { ApiClient } from './api';
import { useAction, usePage } from './hooks';
import { useScope } from './scope';
import type { Role } from './types';
import { Badge, Button, Confirm, Empty, ErrorBox, Field, Notice, Pager, Result, Section, Table, date, label } from './ui';

const publicApi = new ApiClient();
export const validUsername = (value: string) => /^[a-z0-9][a-z0-9._-]{2,63}$/.test(value.trim().toLowerCase());
export const validCode = (value: string) => /^[A-Za-z0-9_-]{43}$/.test(value.trim());

export function Activation({back, activated}: {back: () => void; activated: (username: string) => void}) {
  const [code,setCode] = useState('');
  const [password,setPassword] = useState('');
  const [repeat,setRepeat] = useState('');
  const action = useAction();
  return <>
    <h1>Activate your account</h1>
    <p>Use the private invitation code provided by your RowTrellis administrator. Choose your own password.</p>
    <form onSubmit={e => {
      e.preventDefault();
      if (!validCode(code) || password.length < 15 || password.length > 128 || password !== repeat) {
        action.setError('Check the invitation code and matching passwords.'); return;
      }
      action.run(signal => publicApi.json<{username:string}>('/auth/activate', {
        method:'POST', signal, body:{activation_code:code.trim(), password},
      }), result => {
        setCode('');setPassword('');setRepeat('');activated(result.username);
      });
    }}>
      <Field label="Invitation code"><input required autoComplete="off" spellCheck={false} type="password" maxLength={128} value={code} onChange={e=>setCode(e.target.value)} disabled={action.busy}/></Field>
      <Field label="Choose password" hint="15–128 characters"><input type="password" required minLength={15} maxLength={128} autoComplete="new-password" value={password} onChange={e=>setPassword(e.target.value)} disabled={action.busy}/></Field>
      <Field label="Confirm password"><input type="password" required minLength={15} maxLength={128} autoComplete="new-password" value={repeat} onChange={e=>setRepeat(e.target.value)} disabled={action.busy}/></Field>
      <ErrorBox error={action.error}/>
      <Button kind="primary" type="submit" disabled={action.busy || !validCode(code) || password.length < 15 || password!==repeat}>{action.busy?'Activating…':'Activate account'}</Button>
    </form>
    <p className="login-help">Codes are single-use and expire. If your code no longer works, ask your administrator for a replacement.</p>
    <Button kind="ghost" onClick={back} disabled={action.busy}>Back to sign in</Button>
  </>;
}
type Invitation = {
  invitation_id:string; username:string; display_name:string; role:Role;
  created_at:string; expires_at:string; status:'pending'|'accepted'|'expired'|'revoked';
};
type Issued = Pick<Invitation,'invitation_id'|'username'|'role'|'expires_at'> & {activation_code:string};

export function Invitations() {
  const {api,base} = useScope();
  const list = usePage<Invitation>(api,base+'/invitations');
  const [username,setUsername] = useState('');
  const [name,setName] = useState('');
  const [role,setRole] = useState<Role>('viewer');
  const [hours,setHours] = useState('48');
  const [issued,setIssued] = useState<Issued|null>(null);
  const [revoke,setRevoke] = useState<Invitation|null>(null);
  const [copy,setCopy] = useState('');
  const action = useAction();
  return <>
    <Section title="Invite a new teammate" subtitle="Create a single-use invitation for a new login identity. Existing users can be granted access below.">
      {issued ? <div className="invitation-reveal">
        <Notice tone="success">Invitation created for {issued.username}. Share the code privately with the intended recipient only. It cannot be retrieved again.</Notice>
        <Field label="Activation code" hint={'Expires '+date(issued.expires_at)}><input readOnly className="mono" value={issued.activation_code} onFocus={e=>e.target.select()}/></Field>
        <div className="actions">
          <Button onClick={async()=>{try{await navigator.clipboard.writeText(issued.activation_code);setCopy('Copied. Send using a secure private channel.');}catch{setCopy('Select and copy the code manually.');}}}>Copy code</Button>
          <Button kind="primary" onClick={()=>{setIssued(null);setCopy('');}}>Done — hide code</Button>
        </div>
        {copy&&<p role="status">{copy}</p>}
      </div> : <form onSubmit={e=>{
        e.preventDefault();
        action.run(signal=>api.json<Issued>(base+'/invitations',{method:'POST',signal,body:{
          username:username.trim().toLowerCase(),display_name:name.trim(),role,expires_hours:Number(hours),
        }}), result=>{setIssued(result);setUsername('');setName('');list.first();});
      }}>
        <div className="form-grid">
          <Field label="Invite username" hint="3–64 lowercase letters, numbers, dots, underscores or hyphens"><input required maxLength={64} autoComplete="off" value={username} onChange={e=>setUsername(e.target.value)} disabled={action.busy}/></Field>
          <Field label="Invite display name"><input required maxLength={160} autoComplete="off" value={name} onChange={e=>setName(e.target.value)} disabled={action.busy}/></Field>
          <Field label="Invite role"><select value={role} onChange={e=>setRole(e.target.value as Role)} disabled={action.busy}>{(['viewer','contributor','reviewer','admin'] as Role[]).map(r=><option key={r} value={r}>{label(r)}</option>)}</select></Field>
          <Field label="Expires after"><select value={hours} onChange={e=>setHours(e.target.value)} disabled={action.busy}><option value="24">24 hours</option><option value="48">48 hours</option><option value="168">7 days</option></select></Field>
        </div>
        {role==='admin'&&<Notice>Administrator access includes managing members and approving snapshots. Invite only a trusted administrator.</Notice>}
        <ErrorBox error={action.error}/>
        <Button kind="primary" type="submit" disabled={action.busy||!validUsername(username)||!name.trim()}>{action.busy?'Creating…':'Create invitation'}</Button>
      </form>}
    </Section>
    <Section title="Invitation history" actions={<Button onClick={list.reload}>Refresh</Button>}>
      <Result query={list}>{data=><>
        {data.items.length?<Table label="Invitations" headers={['Invitee','Role','Status','Expires','']}>{data.items.map(i=><tr key={i.invitation_id}><td><strong>{i.display_name}</strong><small className="subline">{i.username}</small></td><td>{label(i.role)}</td><td><Badge value={i.status}/></td><td>{date(i.expires_at)}</td><td>{i.status==='pending'&&<Button kind="danger" disabled={action.busy} onClick={()=>{setRevoke(i);action.clear();}}>Revoke</Button>}</td></tr>)}</Table>:<Empty title="No invitations issued yet"/>}
        <Pager offset={list.offset} count={data.items.length} more={data.next_offset!==null} previous={list.previous} next={list.next}/>
      </>}</Result>
      {revoke&&<Confirm title={'Revoke invitation for '+revoke.username+'?'} danger busy={action.busy} actionLabel="Revoke invitation" cancel={()=>setRevoke(null)} confirm={()=>action.run(signal=>api.json(base+'/invitations/'+revoke.invitation_id,{method:'DELETE',signal}),()=>{if(issued?.invitation_id===revoke.invitation_id)setIssued(null);setRevoke(null);list.reload();})}><p>The code will stop working immediately. Memberships already accepted are managed separately.</p><ErrorBox error={action.error}/></Confirm>}
    </Section>
  </>;
}
