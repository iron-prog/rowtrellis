import { kinds, type Kind, type Mapping, type MappingColumn } from './types';
export const MAX_FILE = 10 * 1024 * 1024;
export const MAX_JSON = 256 * 1024;
export type DraftColumn = MappingColumn & { included: boolean };
export function fileError(file: Pick<File,'size'|'name'>): string | null {
  if (!/\.(csv|xlsx)$/i.test(file.name)) return 'Select a CSV or XLSX file.';
  if (file.size === 0) return 'The file is empty.';
  if (file.size > MAX_FILE) return 'The file exceeds the 10 MiB limit.';
  if (file.name.length > 255 || /[\\/]/.test(file.name) || file.name.trim() !== file.name) return 'Invalid filename.';
  return null;
}
export async function encodeFile(file: Blob): Promise<string> {
  if (!file.size || file.size > MAX_FILE) throw new Error('File must contain 1 byte to 10 MiB.');
  const bytes = new Uint8Array(await file.arrayBuffer());
  // Chunk in multiples of three so separately encoded chunks concatenate exactly.
  const chunk = 24_576;
  const result: string[] = [];
  for (let i = 0; i < bytes.length; i += chunk) {
    result.push(btoa(String.fromCharCode(...bytes.subarray(i, i + chunk))));
  }
  return result.join('');
}
export function suggestedTarget(header: string): string {
  const hit = header.toLowerCase().trim().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g,'');
  return (hit && /^[a-z_]/.test(hit) ? hit : 'field_' + hit).slice(0,80);
}
export type ContractField = { name:string; kind:Kind; required?:boolean };
export function contractFields(rules: unknown): ContractField[] {
  if (!rules || typeof rules !== 'object' || !('fields' in rules) || !Array.isArray(rules.fields)) return [];
  return rules.fields.filter((f): f is ContractField => !!f && typeof f.name === 'string' && kinds.includes(f.kind));
}
export function draftColumns(headers:string[],fields:ContractField[]):DraftColumn[] {
  const used=new Set<string>();
  return headers.map((source,index)=>{
    const suggestion=suggestedTarget(source);
    const field=fields.find(f=>f.name.toLowerCase()===suggestion);
    let target=field?.name ?? suggestion;
    if (used.has(target)) target='field_'+(index+1);
    while (used.has(target)) target='_'+target.slice(0,79);
    used.add(target);
    return {source,target,kind:field?.kind??'string',nullable:field?.required===false,included:!fields.length||!!field};
  });
}
export function toMapping(draft:DraftColumn[],sheet:string|null):Mapping{
  const columns=draft.filter(c=>c.included).map(({included:_,...c})=>c);
  if(!columns.length)throw new Error('Select at least one column.');
  if(columns.length>256)throw new Error('Map at most 256 columns.');
  if(columns.some(c=>!c.source||c.source.trim()!==c.source||!/^[A-Za-z_][A-Za-z0-9_]{0,79}$/.test(c.target)||!kinds.includes(c.kind)))throw new Error('Map each selected column to a valid field name and type.');
  if(new Set(columns.map(c=>c.source)).size!==columns.length||new Set(columns.map(c=>c.target)).size!==columns.length)throw new Error('Each source and target field must be unique.');
  return {columns,...(sheet?{sheet}:{})};
}
export function importMapping(text:string,headers:string[],sheet:string|null):DraftColumn[]{
  if(new TextEncoder().encode(text).length>MAX_JSON)throw new Error('Mapping JSON exceeds 256 KiB.');
  const obj:unknown=JSON.parse(text);
  if(!obj||typeof obj!=='object'||!('columns' in obj)||!Array.isArray(obj.columns))throw new Error('Expected mapping JSON with a columns array.');
  if('sheet' in obj&&obj.sheet!=null&&obj.sheet!==sheet)throw new Error('Mapping worksheet does not match the inspected file.');
  const imported:DraftColumn[]=obj.columns.map((c:unknown)=>{
    if(!c||typeof c!=='object'||!('source'in c)||typeof c.source!=='string'||!('target'in c)||typeof c.target!=='string'||!('kind'in c)||!kinds.includes(c.kind as Kind)||!headers.includes(c.source)||('nullable'in c&&typeof c.nullable!=='boolean'))throw new Error('Mapping contains an invalid or unknown column.');
    return {source:c.source,target:c.target,kind:c.kind as Kind,nullable:'nullable'in c?!!c.nullable:false,included:true};
  });
  toMapping(imported,sheet);
  return headers.map(h=>imported.find(c=>c.source===h)??{source:h,target:suggestedTarget(h),kind:'string',nullable:false,included:false});
}
