/** A single, self-hosted mark for public, mobile and authenticated surfaces. */
export const PRODUCT_NAME = 'RowTrellis';
export const PRODUCT_TAGLINE = 'Validate. Compare. Approve.';
export const BRAND_MARK = '/brand/rowtrellis-mark.svg';

export function BrandMark() {
  // The adjacent wordmark provides the accessible name; the artwork is decorative.
  return <img className="brand-mark" src={BRAND_MARK} width={64} height={64} alt="" />;
}

export function Brand() {
  return <div className="brand">
    <BrandMark/>
    <div>{PRODUCT_NAME}<span>{PRODUCT_TAGLINE}</span></div>
  </div>;
}
