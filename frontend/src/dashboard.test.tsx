import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { App } from './app';
import { Brand, BRAND_MARK } from './brand';
import { ApiClient } from './api';
import { Datasets, Suppliers } from './catalog';
import { Overview } from './overview';
import { ScopeProvider, scopeValue } from './scope';
import { AccountSettings } from './settings';
import { Table } from './ui';
import type { ReactNode } from 'react';
import type { Role } from './types';

function render(role: Role, children: ReactNode) {
  const scope = scopeValue(new ApiClient(), { workspace_id: 'test-workspace', name: '<Test & Workspace>', slug: 'test', role },
    { account_id: 'test-account', username: 'qa', display_name: 'Synthetic User' }, () => {}, () => {});
  return renderToStaticMarkup(<ScopeProvider value={scope}>{children}</ScopeProvider>);
}

describe('dashboard component markup', () => {
  it('starts with a sign-in form, not authenticated content', () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).toContain('<h1>Sign in</h1>');
    expect(html.toLowerCase()).toContain('autocomplete="username"');
    expect(html).toContain('type="password"');
    expect(html.toLowerCase()).toContain('autocomplete="current-password"');
    expect(html).not.toContain('Workspace overview');
    expect(html).not.toContain('access_token');
  });

  it('renders the same local, decorative mark and product name throughout the signed-out UI', () => {
    const html = renderToStaticMarkup(<Brand/>);
    expect(html).toContain('RowTrellis');
    expect(html).toContain('Validate. Compare. Approve.');
    expect(html).toContain(`src="${BRAND_MARK}"`);
    expect(html).toContain('alt=""');
    const login = renderToStaticMarkup(<App/>);
    expect(login).toContain('Access your RowTrellis workspace.');
    expect(login).not.toContain('DataGuard');
  });

  it('shows creation controls only for administrators', () => {
    for (const role of ['admin', 'contributor', 'reviewer', 'viewer'] as const) {
      const html = render(role, <><Suppliers/><Datasets/></>);
      expect(html.includes('+ New supplier')).toBe(role === 'admin');
      expect(html.includes('+ New dataset')).toBe(role === 'admin');
    }
  });

  it('renders workspace names as text and loading status without invented totals', () => {
    const html = render('viewer', <Overview />);
    expect(html).toContain('&lt;Test &amp; Workspace&gt;');
    expect(html).toContain('role="status"');
    expect(html).not.toContain('Accepted snapshots');
  });

  it('renders labeled data tables and account security controls', () => {
    const html = renderToStaticMarkup(<Table label="Records" headers={['Key']}><tr><td>Record</td></tr></Table>);
    expect(html).toContain('<table aria-label="Records">');
    expect(html).toContain('scope="col"');
    const account = render('viewer', <AccountSettings signedOut={() => {}} />);
    expect(account).toContain('Change password');
    expect(account).toContain('Sign out everywhere');
    expect(account.toLowerCase()).toContain('autocomplete="new-password"');
  });
});
