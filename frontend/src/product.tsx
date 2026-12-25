import { BrandMark, PRODUCT_NAME } from './brand';

/** Public, factual product information; no registration form, analytics or real data. */
export function ProductPage(){
  return <main className="product-page">
    <header className="product-nav"><a className="product-brand" href="/product"><BrandMark/>{PRODUCT_NAME}</a><a className="button primary" href="/">Sign in</a></header>
    <div className="product-wrap">
      <section className="product-hero">
        <div>
          <p className="product-kicker">Supplier data quality and approval</p>
          <h1>Know what changed before you accept the data.</h1>
          <p>Validate incoming spreadsheet feeds against your business rules, compare them with the last accepted version, and give your team a clear review history.</p>
          <div className="actions"><a className="button primary" href="/">Access your workspace</a><a className="button" href="#workflow">See the workflow</a></div>
          <p className="product-small">Self-hosted. Access is invitation-based; contact your installation administrator for a pilot workspace.</p>
        </div>
        <section className="product-preview" aria-label="Illustrative inventory validation">
          <div className="product-preview-head"><div><strong>Inventory feed</strong><p>Synthetic example · Full replacement</p></div><span className="sample-status">Blocked</span></div>
          <table><thead><tr><th>SKU</th><th>Stock</th><th>Stock check</th></tr></thead><tbody><tr><td>000101</td><td>20</td><td><span className="sample-pass">Pass</span></td></tr><tr><td>000102</td><td>−5</td><td><span className="sample-error">Invalid</span></td></tr><tr><td>000103</td><td>5</td><td><span className="sample-pass">Pass</span></td></tr></tbody></table>
          <div className="product-preview-note"><strong>Blocking finding</strong><p>Stock for SKU 000102 cannot be negative. A corrected file is required before acceptance.</p></div>
          <div className="product-preview-foot">Last accepted snapshot remains unchanged.</div>
        </section>
      </section>
      <section id="workflow" className="product-flow">
        <h2>From incoming file to an accepted snapshot</h2>
        <div className="product-flow-grid">
          <article><h3>Bring your existing files</h3><p>Upload CSV or XLSX, inspect the headers and map supplier columns into a canonical schema.</p></article>
          <article><h3>Validate and compare</h3><p>Apply versioned contracts and business rules. See added, modified and removed rows for full or delta feeds.</p></article>
          <article><h3>Review and approve</h3><p>Keep a deliberate approval step and a versioned history. Authorized reviewers decide what becomes accepted.</p></article>
        </div>
      </section>
      <section className="product-details">
        <div><h2>Designed for recurring supplier feeds</h2><p>Start with one inventory or catalog dataset. A guided workspace setup helps your administrator define a contract, invite the team and establish an accepted baseline.</p></div>
        <div><h3>Supported today</h3><ul><li>CSV and XLSX inputs</li><li>Full and delta comparisons</li><li>Role-based workspace access</li><li>Validation reports, snapshots and audit records</li><li>Self-hosted deployment with backup and monitoring tools</li></ul></div>
      </section>
    </div>
    <footer className="product-footer"><span>RowTrellis · Self-hosted pilot release</span><a href="/">Sign in or activate an invitation</a></footer>
  </main>;
}
