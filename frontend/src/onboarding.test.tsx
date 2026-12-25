import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { ProductPage } from './product';
import { Activation, validCode, validUsername } from './enrollment';
import { setupSteps, slugFor, type Progress } from './onboarding';

const initial:Progress={dataset:null,contract_published:false,submission:null,validation_completed:false,comparison_completed:false,accepted_snapshot_id:null};
const selected={...initial,dataset:{dataset_id:'d1',name:'Inventory',supplier_name:'Supplier'},contract_published:true};

describe('customer setup',()=>{
  it('requires an actual accepted snapshot for completion',()=>{
    const staged:Progress={...selected,submission:{submission_id:'s1',status:'blocked'},validation_completed:true,comparison_completed:true};
    expect(setupSteps(staged,'admin').map(s=>s.complete)).toEqual([true,true,true,true,true,false]);
    expect(setupSteps({...staged,accepted_snapshot_id:'a1'},'viewer').every(s=>s.complete)).toBe(true);
  });
  it('keeps role-specific actions distinct',()=>{
    expect(setupSteps(selected,'viewer').every(s=>!s.allowed)).toBe(true);
    const writer=setupSteps(selected,'contributor');
    expect(writer.map(s=>s.allowed)).toEqual([false,false,true,true,true,false]);
    expect(setupSteps(selected,'reviewer').map(s=>s.allowed)).toEqual([false,false,false,false,false,true]);
  });
  it('scopes submission navigation to the selected dataset',()=>{
    const step=setupSteps({...selected,submission:{submission_id:'s1',status:'ready'}},'admin')[3]!;
    expect(step.route).toEqual({page:'submission',datasetId:'d1',submissionId:'s1'});
    expect(setupSteps(initial,'admin').every(s=>!s.complete)).toBe(true);
  });
  it('checks safe field shapes',()=>{
    expect(slugFor('  Supplier Inventory! ')).toBe('supplier-inventory');
    expect(validUsername('Valid.user-1')).toBe(true);
    expect(validUsername('bad/user')).toBe(false);
    expect(validCode('a'.repeat(43))).toBe(true);
    expect(validCode('a'.repeat(42))).toBe(false);
  });
  it('public product page renders only illustrative data and sign-in access',()=>{
    const html=renderToStaticMarkup(<ProductPage/>);
    expect(html).toContain('Synthetic example');
    expect(html).toContain('RowTrellis');
    expect(html).toContain('src="/brand/rowtrellis-mark.svg"');
    expect(html).not.toContain('DataGuard');
    expect(html).toContain('href="/"');
    expect(html).toContain('invitation-based');
    expect(html).not.toContain('<form');
    expect(html).not.toContain('access_token');
  });
  it('activation does not expose a code or use URL credentials',()=>{
    const html=renderToStaticMarkup(<Activation back={()=>{}} activated={()=>{}}/>);
    expect(html).toContain('Activate your account');
    expect(html).toContain('Invitation code');
    expect(html).toContain('type="password"');
    expect(html.toLowerCase()).toContain('autocomplete="new-password"');
    expect(html).not.toContain('access_token');
  });
});
