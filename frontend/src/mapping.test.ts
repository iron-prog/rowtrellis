import { describe, expect, it } from 'vitest';
import { draftColumns, encodeFile, fileError, importMapping, MAX_FILE, suggestedTarget, toMapping } from './mapping';
import { can } from './types';

describe('bounded file transport',()=>{
  it('validates size, name and extension before transmission',()=>{
    expect(fileError({name:'ok.CSV',size:MAX_FILE})).toBeNull();
    expect(fileError({name:'bad.csv',size:MAX_FILE+1})).toMatch(/10 MiB/);
    expect(fileError({name:'bad.csv',size:0})).toMatch(/empty/);
    expect(fileError({name:'bad.exe',size:10})).toMatch(/CSV or XLSX/);
    expect(fileError({name:'../bad.csv',size:10})).toMatch(/filename/);
  });
  it('encodes every byte exactly across chunk boundaries',async()=>{
    for(const size of [1,2,3,24_575,24_576,24_577,100_003]){
      const bytes=Uint8Array.from({length:size},(_,i)=>i%256);
      expect(await encodeFile(new Blob([bytes]))).toBe(Buffer.from(bytes).toString('base64'));
    }
  });
  it('rejects empty blobs',async()=>{await expect(encodeFile(new Blob())).rejects.toThrow();});
});
describe('column mapping',()=>{
  it('suggests contract types and excludes extra fields',()=>{
    const draft=draftColumns(['SKU','Stock','Note'],[{name:'sku',kind:'string'},{name:'stock',kind:'integer'}]);
    expect(toMapping(draft,null)).toEqual({columns:[
      {source:'SKU',target:'sku',kind:'string',nullable:false},{source:'Stock',target:'stock',kind:'integer',nullable:false}
    ]});
  });
  it('generates valid unique target names',()=>{
    expect(suggestedTarget('2026 Price')).toBe('field_2026_price');
    const result=draftColumns(['A B','A-B','field_2'],[]);
    expect(new Set(result.map(x=>x.target)).size).toBe(3);
  });
  it('rejects missing and duplicate targets',()=>{
    const rows=draftColumns(['A','B'],[]);
    expect(()=>toMapping(rows.map(r=>({...r,included:false})),null)).toThrow('at least one');
    expect(()=>toMapping(rows.map(r=>({...r,target:'same'})),null)).toThrow('unique');
    expect(()=>toMapping(rows.map(r=>({...r,target:'1wrong'})),null)).toThrow('valid field');
  });
  it('imports only inspected headers with exact types and sheet',()=>{
    const text=JSON.stringify({columns:[{source:'A',target:'sku',kind:'string',nullable:true}],sheet:'One'});
    expect(toMapping(importMapping(text,['A','B'],'One'),'One')).toEqual({columns:[{source:'A',target:'sku',kind:'string',nullable:true}],sheet:'One'});
    expect(()=>importMapping(text,['A','B'],'Two')).toThrow('worksheet');
    expect(()=>importMapping(text,['B'],'One')).toThrow('unknown column');
    expect(()=>importMapping('{"columns":[{"source":"A","target":"a","kind":"float"}]}',['A'],null)).toThrow();
  });
});
describe('permission visibility',()=>{
  it('matches the four server role capabilities',()=>{
    expect(can('admin','manage')).toBe(true);expect(can('contributor','write')).toBe(true);
    expect(can('contributor','review')).toBe(false);expect(can('reviewer','review')).toBe(true);
    expect(can('reviewer','write')).toBe(false);expect(can('reviewer','audit')).toBe(true);
    for(const permission of ['manage','write','review','audit'] as const)expect(can('viewer',permission)).toBe(false);
  });
});
