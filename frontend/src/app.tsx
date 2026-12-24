import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ApiClient, errorMessage, workspacePath } from './api';
import { useAction, usePage, useQuery } from './hooks';
import { ScopeProvider, scopeValue } from './scope';
import { can, type Account, type Navigate, type Permission, type Route, type Session, type Workspace } from './types';
import { Badge, Button, Empty, ErrorBox, Field, Loading, Notice, Pager, Result, label } from './ui';
import { Overview } from './overview';
import { Datasets, Suppliers } from './catalog';
import { DatasetView, SubmissionView } from './workflow';
import { AccountSettings, AuditLog, Members } from './settings';
import { Jobs } from './jobs';
import { Activation } from './enrollment';
import { Onboarding } from './onboarding';
import { ProductPage } from './product';

const publicApi=new ApiClient();
function Brand(){return <div className="brand"><div className="brand-mark" aria-hidden="true"><i/><i/><i/></div><div>DataGuard<span>Data quality workspace</span></div></div>;}
function Login({onLogin,reason}:{onLogin:(s:Session)=>void;reason:string}){
  const [username,setUsername]=useState('');const [password,setPassword]=useState('');
  const action=useAction();
  const [activate,setActivate]=useState(false);
  const [activationNotice,setActivationNotice]=useState('');
  return <main className="login-page">
    <aside className="login-aside"><Brand/><div className="login-aside-body">
      <div className="login-visual" aria-hidden="true">
        <div><span className="signal-square">01</span><div><strong>Supplier feeds</strong><small>CSV & XLSX</small></div><span className="visual-tag">Ingest</span></div>
        <span className="visual-connector"/>
        <div><span className="signal-square">02</span><div><strong>Business validation</strong><small>Contracts & findings</small></div><span className="visual-tag">Verify</span></div>
        <span className="visual-connector"/>
        <div className="visual-final"><span className="signal-square">✓</span><div><strong>Accepted snapshots</strong><small>Reviewed, versioned data</small></div><span className="visual-tag">Approve</span></div>
      </div>
      <h2>Trust the data you approve.</h2><p>Validate incoming supplier files, review changes, and maintain a reliable history of accepted data.</p>
    </div><div className="login-footer">Self-hosted · Workspace-scoped access</div></aside>
    <div className="login-main"><div className="login-form"><div className="login-mobile-brand"><Brand/></div>
      {activate?<Activation back={()=>setActivate(false)} activated={name=>{setUsername(name);setPassword('');setActivationNotice('Account activated. Sign in with your chosen password.');setActivate(false);}}/>:<>
      <h1>Sign in</h1><p>Access your DataGuard workspace.</p>
      {activationNotice&&<Notice tone="success">{activationNotice}</Notice>}
      {reason&&<Notice>{reason}</Notice>}
      <form onSubmit={e=>{e.preventDefault();action.run(signal=>publicApi.json<Session>('/auth/login',{method:'POST',signal,body:{username:username.trim(),password}}),session=>{setPassword('');onLogin(session);});}}>
        <Field label="Username"><input required maxLength={64} autoComplete="username" value={username} onChange={e=>setUsername(e.target.value)} disabled={action.busy} placeholder="Your username"/></Field>
        <Field label="Password"><input required maxLength={128} type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)} disabled={action.busy} placeholder="Your password"/></Field>
        <ErrorBox error={action.error}/><Button kind="primary" type="submit" disabled={action.busy||!username.trim()||!password}>{action.busy?'Signing in…':'Sign in'}</Button>
      </form><p className="login-help">Have a private invitation code?</p><Button kind="ghost" onClick={()=>{setPassword('');setActivationNotice('');action.clear();setActivate(true);}} disabled={action.busy}>Activate invitation</Button>
      <p className="login-help">Need access? Contact your DataGuard administrator. <a href="/product">About DataGuard</a></p></>}
    </div></div>
  </main>;
}

export function App(){
  return typeof window!=='undefined'&&window.location.pathname==='/product'?<ProductPage/>:<SessionApp/>;
}
function SessionApp(){
  const [session,setSession]=useState<Session|null>(null);
  const active=useRef<Session|null>(null);
  const [reason,setReason]=useState('');
  const signOut=useCallback((message:string)=>{active.current=null;setSession(null);setReason(message);},[]);
  const login=useCallback((s:Session)=>{
    if(typeof s.access_token!=='string'||!s.access_token||!Number.isFinite(Date.parse(s.expires_at))||Date.parse(s.expires_at)<=Date.now()){setReason('The server returned an invalid or expired session.');return;}
    active.current=s;setReason('');setSession(s);
  },[]);
  const api=useMemo(()=>session?new ApiClient({token:session.access_token,onUnauthorized:()=>{if(active.current===session)signOut('Your session expired or is no longer valid. Sign in again.');}}):null,[session,signOut]);
  useEffect(()=>{
    if(!session)return;
    const timer=setTimeout(()=>{if(active.current===session)signOut('Your session expired. Sign in again.');},Math.max(0,Date.parse(session.expires_at)-Date.now()));
    return()=>clearTimeout(timer);
  },[session,signOut]);
  const logout=()=>{
    if(!api||!session)return;
    // Remove the credential and workspace immediately, even if the network fails.
    signOut('Signed out.');
    api.json('/auth/logout',{method:'POST'}).catch(error=>{
      if(!active.current)setReason('Signed out locally. Server session revocation could not be confirmed. '+errorMessage(error));
    });
  };
  if(!api||!session)return <Login onLogin={login} reason={reason}/>;
  return <Authenticated api={api} logout={logout} signedOut={signOut}/>;
}
function Authenticated({api,logout,signedOut}:{api:ApiClient;logout:()=>void;signedOut:(reason:string)=>void}){
  const me=useQuery<Account>(api,'/auth/me');
  const workspaces=usePage<Workspace>(api,'/workspaces',100);
  const [chosen,setChosen]=useState<string|null>(null);
  const selected=chosen??workspaces.data?.items[0]?.workspace_id??'';
  const refresh=()=>workspaces.reload();
  if(me.loading||me.error)return <div className="no-workspace"><Brand/><section className="panel">
    {me.loading?<Loading/>:<ErrorBox error={me.error} retry={me.reload}/>}
    <Button onClick={logout}>Sign out</Button>
  </section></div>;
  return <Result query={me}>{account=><>
    <div className="shell">
      {selected?<WorkspaceView key={selected} api={api} account={account} selected={selected} workspaces={workspaces} choose={setChosen} logout={logout} signedOut={signedOut} refresh={refresh}/>
        :<div className="no-workspace"><Brand/><section className="panel"><Result query={workspaces}>{data=>data.items.length?<Loading/>:<Empty title="No workspace access" detail="Your account is active but has no workspace membership. Ask an administrator to grant access."/>}</Result>
          <div className="actions"><Button onClick={workspaces.reload}>Refresh memberships</Button><Button onClick={logout}>Sign out</Button></div></section></div>}
    </div>
  </>}</Result>;
}
type WorkspacePages=ReturnType<typeof usePage<Workspace>>;
const links: {title:string;page:'overview'|'datasets'|'suppliers'|'review'|'snapshots'|'audit'|'members'|'account'|'jobs'|'onboarding';symbol:string;permission?:Permission}[]=[
  {title:'Overview',page:'overview',symbol:'◫'},{title:'Getting started',page:'onboarding',symbol:'↗'},{title:'Suppliers',page:'suppliers',symbol:'◈'},
  {title:'Datasets',page:'datasets',symbol:'▤'},{title:'Review queue',page:'review',symbol:'✓'},
  {title:'Snapshots',page:'snapshots',symbol:'▧'},{title:'Jobs',page:'jobs',symbol:'◷'},
  {title:'Audit log',page:'audit',symbol:'≡',permission:'audit'},{title:'Members',page:'members',symbol:'♙',permission:'manage'},
  {title:'Account',page:'account',symbol:'⚙'},
];
function WorkspaceView({api,account,selected,workspaces,choose,logout,signedOut,refresh}:{api:ApiClient;account:Account;selected:string;workspaces:WorkspacePages;choose:(s:string)=>void;logout:()=>void;signedOut:(r:string)=>void;refresh:()=>void}){
  const current=useQuery<Workspace>(api,workspacePath(selected));
  const [route,setRoute]=useState<Route>({page:'overview'});
  const [menu,setMenu]=useState(false);
  const navigate:Navigate=route=>{setRoute(route);setMenu(false);window.scrollTo(0,0);};
  const activePage=route.page==='dataset'?(route.tab==='review'?'review':route.tab==='snapshots'?'snapshots':'datasets'):route.page==='submission'?'datasets':route.page;
  const known=current.data??workspaces.data?.items.find(w=>w.workspace_id===selected);
  const routePermission=links.find(l=>l.page===activePage)?.permission;
  const context=current.data?scopeValue(api,current.data,account,navigate,()=>{current.reload();refresh();}):null;
  return <>
    <a href="#main-content" className="skip">Skip to content</a>
    <aside className={'sidebar '+(menu?'mobile-open':'')}><Brand/>
      <div className="workspace-control"><label htmlFor="workspace-select">Workspace</label>
        <select id="workspace-select" value={selected} onChange={e=>choose(e.target.value)} disabled={workspaces.loading}>
          {!(workspaces.data?.items.some(w=>w.workspace_id===selected))&&<option value={selected}>{known?.name??'Current workspace'}</option>}
          {workspaces.data?.items.map(w=><option key={w.workspace_id} value={w.workspace_id}>{w.name}</option>)}
        </select>
        <ErrorBox error={workspaces.error} retry={workspaces.reload}/>
        {workspaces.data&&(workspaces.offset>0||workspaces.data.next_offset!==null)&&<Pager offset={workspaces.offset} count={workspaces.data.items.length} more={workspaces.data.next_offset!==null} previous={workspaces.previous} next={workspaces.next}/>}
      </div>
      <nav aria-label="Main navigation" className="nav-list">
        {links.filter(l=>!l.permission||(current.data&&can(current.data.role,l.permission))).map(l=><button key={l.page} onClick={()=>navigate({page:l.page})} className={activePage===l.page?'active':''} aria-current={activePage===l.page?'page':undefined}><span className="nav-symbol" aria-hidden="true">{l.symbol}</span>{l.title}</button>)}
      </nav>
      <div className="sidebar-bottom"><div className="avatar">{account.display_name.slice(0,1).toUpperCase()}</div><div className="account-summary"><strong>{account.display_name}</strong><span>{current.data?label(current.data.role):'Member'}</span></div><Button kind="ghost" onClick={logout}>Sign out</Button></div>
    </aside>
    <div className="workspace-main">
      <header className="topbar"><div className="topbar-left"><button className="mobile-toggle button ghost" aria-expanded={menu} onClick={()=>setMenu(!menu)} aria-label="Toggle navigation">☰</button><strong>{known?.name??'Workspace'}</strong><span className="topbar-divider"/><span>{links.find(l=>l.page===activePage)?.title??'Datasets'}</span></div><div className="actions">{current.data&&<Badge value={current.data.role}/>}<Button kind="ghost" onClick={()=>{current.reload();refresh();}}>Refresh access</Button></div></header>
      <main id="main-content" tabIndex={-1} className="content">
        {current.loading?<Loading/>:current.error?<><ErrorBox error={current.error} retry={()=>{current.reload();refresh();}}/><Empty title="Workspace unavailable" detail="Select another workspace or refresh your memberships." action={<Button onClick={logout}>Sign out</Button>}/></>:context?
          <ScopeProvider value={context}>
            <div key={JSON.stringify(route)+':'+context.workspace.role} className="page-content">
              {routePermission&&!can(context.workspace.role,routePermission)?<Empty title="Access not permitted" detail="Your current workspace role does not permit this page."/>:
                route.page==='overview'?<Overview/>:route.page==='onboarding'?<Onboarding initialDatasetId={route.datasetId}/>:route.page==='suppliers'?<Suppliers/>:route.page==='datasets'?<Datasets initialSupplier={route.supplierId}/>:route.page==='review'?<Datasets tab="review"/>:route.page==='snapshots'?<Datasets tab="snapshots"/>:route.page==='dataset'?<DatasetView id={route.datasetId} tab={route.tab}/>:route.page==='submission'?<SubmissionView datasetId={route.datasetId} submissionId={route.submissionId}/>:route.page==='jobs'?<Jobs/>:route.page==='members'?<Members/>:route.page==='audit'?<AuditLog/>:<AccountSettings signedOut={signedOut}/>}
            </div>
          </ScopeProvider>:null}
      </main>
    </div>
  </>;
}
