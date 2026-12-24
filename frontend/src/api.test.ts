import { describe, expect, it, vi } from 'vitest';
import { ApiClient, ApiError, paginated, parseExactJson, workspacePath } from './api';

const response = (data: unknown, status=200) => new Response(JSON.stringify(data), {status,headers:{'Content-Type':'application/json'}});
describe('same-origin API client', () => {
  it('scopes calls and sends bearer only in the header; disables redirects and caching', async () => {
    const request=vi.fn<typeof fetch>().mockResolvedValue(response({items:[]}));
    const api=new ApiClient({token:'synthetic-test-token',request});
    await api.get(workspacePath('test')+'/datasets');
    expect(request).toHaveBeenCalledWith('/api/v1/workspaces/test/datasets',expect.objectContaining({cache:'no-store',redirect:'error',credentials:'omit'}));
    const options=request.mock.calls[0]?.[1];
    const headers=options?.headers as Headers;
    expect(headers.get('Authorization')).toBe('Bearer synthetic-test-token');
    expect(request.mock.calls[0]?.[0]).not.toContain('synthetic-test-token');
  });
  it('does not send credentials on public login',async()=>{
    const request=vi.fn<typeof fetch>().mockResolvedValue(response({}));
    await new ApiClient({request}).json('/auth/login',{method:'POST',body:{username:'a',password:'synthetic'}});
    expect((request.mock.calls[0]?.[1]?.headers as Headers).get('Authorization')).toBeNull();
  });
  it('revokes client state only for an authenticated 401',async()=>{
    const expired=vi.fn();
    const request=vi.fn<typeof fetch>().mockResolvedValueOnce(response({error:'unauthorized',message:'No session'},401)).mockResolvedValueOnce(response({},403));
    const api=new ApiClient({token:'synthetic',onUnauthorized:expired,request});
    await expect(api.get('/auth/me')).rejects.toMatchObject({status:401});
    await expect(api.get('/workspaces')).rejects.toMatchObject({status:403});
    expect(expired).toHaveBeenCalledTimes(1);
  });
  it('reports safe request errors and does not retry writes',async()=>{
    const request=vi.fn<typeof fetch>().mockResolvedValue(response({error:'row_width',message:'Record width differs',source_row:3},422));
    const api=new ApiClient({request});
    await expect(api.json('/test',{method:'POST',body:{}})).rejects.toMatchObject({status:422,code:'row_width',row:3});
    expect(request).toHaveBeenCalledTimes(1);
  });
  it('returns undefined for 204 and rejects unexpected JSON',async()=>{
    const request=vi.fn<typeof fetch>().mockResolvedValueOnce(new Response(null,{status:204})).mockResolvedValueOnce(new Response('not json',{status:200}));
    const api=new ApiClient({request});
    await expect(api.json('/auth/logout',{method:'POST'})).resolves.toBeUndefined();
    await expect(api.get('/workspaces')).rejects.toBeInstanceOf(ApiError);
  });
  it('does not reserialize contract integers',async()=>{
    const request=vi.fn<typeof fetch>().mockResolvedValue(response({}));
    const raw='{"maximum":9223372036854775807}';
    await new ApiClient({request}).json('/contract',{method:'POST',rawJson:raw});
    expect(request.mock.calls[0]?.[1]?.body).toBe(raw);
  });
  it('rejects foreign URLs and exposes an offline error',async()=>{
    const request=vi.fn<typeof fetch>().mockRejectedValue(new TypeError('offline'));
    const api=new ApiClient({request});
    await expect(api.get('//example.com')).rejects.toThrow('Invalid API path');
    await expect(api.get('/workspaces')).rejects.toMatchObject({code:'network'});
    expect(request).toHaveBeenCalledTimes(1);
  });
});
describe('exact JSON and pagination',()=>{
  it('preserves large signed integers and quoted decimals exactly',()=>{
    expect(parseExactJson('{"large":9223372036854775807,"negative":-9223372036854775808,"safe":9007199254740991,"decimal":"12.50","escaped":"number \\"9223372036854775807\\"","a":[0,2]}')).toEqual({
      large:'9223372036854775807',negative:'-9223372036854775808',safe:9007199254740991,decimal:'12.50',escaped:'number "9223372036854775807"',a:[0,2]
    });
  });
  it('retains query parameters when adding pagination',()=>{
    expect(paginated('/items?include_values=true',20)).toBe('/items?include_values=true&offset=20&limit=20');
    expect(paginated('/items')).toBe('/items?offset=0&limit=20');
  });
});
